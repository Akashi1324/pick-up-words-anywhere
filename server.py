#!/usr/bin/env python3
"""Loopback-only personal vocabulary notebook."""
import argparse
import json
import mimetypes
import os
import re
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
from urllib.request import build_opener, ProxyHandler

from dictionary_store import DictionaryError
from notebook import (Notebook, TIMEZONE, LOOKUP_SOURCE_LABELS, safe_date, markdown,
                      japanese_word, lookup_language, notebook_language, validate_lookup_source)

ROOT = Path(__file__).resolve().parent
APPLICATION_ID = 'pick-up-words-anywhere'
API_VERSION = 1
CHROME_ORIGIN = 'chrome-extension://cafcjibdmoaoejpjkjofhfnkfhnmmije'


class Application:
    def __init__(self, base=ROOT, notebook_base=None):
        from dictionary_store import Store
        self.base = Path(base)
        self.store = Store(base=self.base)
        self.notebook = Notebook(notebook_base or self.base)
        self.books = {'en': self.notebook, 'ja': Notebook(notebook_base or self.base, language='ja')}
        self.csrf = secrets.token_urlsafe(32)
        self.ready = False
        self.index_error = None
        self.lookup_lock = threading.Lock()
        self.japanese = None
        self.japanese_ready = False
        self.japanese_error = None

    def initialize(self):
        self.ready = False
        self.index_error = None
        try:
            statuses = self.store.ensure_index()
            self.ready = any(source['ready'] for source in statuses)
            if not self.ready:
                self.index_error = next((source['error'] for source in statuses if source['exists'] and source['error']),
                                        'No English lookup dictionaries found. Add a supported MDX file under dictionaries/ '
                                        'or set its path in dictionaries.json, then restart.')
        except Exception:
            self.index_error = 'Could not prepare the dictionary index. Check file permissions and disk space, then restart.'

    def initialize_japanese(self):
        self.japanese_ready = False
        self.japanese_error = None
        try:
            from japanese_dictionary import JapaneseDictionaryService
            self.japanese = JapaneseDictionaryService(base=self.base)
            self.japanese.prepare()
            self.japanese_ready = True
        except DictionaryError as exc:
            self.japanese_error = str(exc)
        except Exception:
            self.japanese_error = 'Could not prepare the Japanese indexes. Check the dictionary settings and file permissions, then restart.'

    def lookup(self, word, lookup_source='unknown', lang='auto'):
        if lookup_language(word, lang) == 'ja':
            word = japanese_word(word)
            if not self.japanese_ready:
                raise ValueError(self.japanese_error or 'The Japanese dictionaries are being indexed. Try again shortly.')
            entry = self.japanese.lookup(word)
            if not entry:
                raise KeyError('No Japanese entry found. Try the dictionary form, kanji or kana spelling.')
            return self.books['ja'].save(entry, lookup_source=lookup_source)
        from entry_parser import build_entry
        if not self.ready:
            raise ValueError(self.index_error or 'The local dictionaries are being indexed. Try again shortly.')
        with self.lookup_lock:
            entry = build_entry(word, self.store)
            if not entry or not (entry.get('senses') or entry.get('specialist')):
                raise KeyError('No usable entry found in the local dictionaries. Check the spelling.')
            return self.notebook.save(entry, lookup_source=lookup_source)


def handler(app):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass  # Do not log the user's query history.

        def respond(self, code, data, content_type='application/json; charset=utf-8', filename=None):
            if isinstance(data, (dict,list)):
                data = json.dumps(data, ensure_ascii=False).encode()
            elif isinstance(data, str):
                data = data.encode()
            self.send_response(code)
            self.send_header('Content-Type',content_type)
            self.send_header('Content-Length',str(len(data)))
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Content-Type-Options','nosniff')
            policy = ("sandbox; default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'"
                      if content_type.startswith('image/') else
                      "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
            self.send_header('Content-Security-Policy',policy)
            self.send_header('Referrer-Policy','no-referrer')
            if self.headers.get('Origin') == CHROME_ORIGIN and urlsplit(self.path).path in ('/api/status','/api/lookup'):
                self.send_header('Access-Control-Allow-Origin',CHROME_ORIGIN)
                self.send_header('Vary','Origin')
            if filename:
                self.send_header('Content-Disposition',f'attachment; filename="{filename}"')
            self.end_headers();self.wfile.write(data)

        def allowed(self, mutation=False):
            hosts = {f'127.0.0.1:{self.server.server_port}',f'localhost:{self.server.server_port}'}
            if self.headers.get('Host') not in hosts:
                return False
            origin = self.headers.get('Origin')
            if origin == CHROME_ORIGIN:
                route = (self.command, urlsplit(self.path).path)
                if route not in {('GET','/api/status'), ('POST','/api/lookup'), ('OPTIONS','/api/lookup')}:
                    return False
            elif origin and origin not in {'http://'+h for h in hosts}:
                return False
            if mutation:
                return secrets.compare_digest(self.headers.get('X-CSRF-Token',''),app.csrf)
            return True

        def body(self):
            if self.headers.get('Content-Type','').split(';')[0]!='application/json':
                raise ValueError('Send the request as JSON.')
            length = int(self.headers.get('Content-Length','0'))
            if not 0<length<=100000:
                raise ValueError('The request body is empty or too large.')
            value=json.loads(self.rfile.read(length))
            if not isinstance(value,dict):
                raise ValueError('Send a JSON object.')
            return value

        def lookup_source(self, body):
            origin = self.headers.get('Origin')
            if origin == CHROME_ORIGIN:
                # Older installed extensions already send this exact Origin.
                return 'chrome'
            if 'lookup_source' in body:
                return validate_lookup_source(body['lookup_source'])
            # Zotero 0.1.3 uses privileged HTTP and includes the application
            # name in its UA. A missing Origin alone is not provenance.
            if not origin and re.search(r'\bZotero/[0-9]', self.headers.get('User-Agent',''), re.I):
                return 'zotero'
            # Old same-origin forms did not label ordinary typed lookups.
            if origin in {f'http://localhost:{self.server.server_port}',
                          f'http://127.0.0.1:{self.server.server_port}'}:
                return 'manual'
            return 'unknown'

        def dispatch(self):
            mutation=self.command in ('POST','PATCH')
            if not self.allowed(mutation):
                return self.respond(403,{'error':'Local access only. Refresh the notebook and try again.'})
            url=urlsplit(self.path);q=parse_qs(url.query);path=url.path
            try:
                if self.command=='OPTIONS':
                    requested={h.strip().lower() for h in self.headers.get('Access-Control-Request-Headers','').split(',') if h.strip()}
                    if (self.headers.get('Origin') != CHROME_ORIGIN or path!='/api/lookup'
                            or self.headers.get('Access-Control-Request-Method')!='POST'
                            or not requested <= {'content-type','x-csrf-token'}):
                        return self.respond(403,{'error':'This cross-origin request is not allowed.'})
                    self.send_response(204)
                    self.send_header('Access-Control-Allow-Origin',CHROME_ORIGIN)
                    self.send_header('Access-Control-Allow-Methods','POST')
                    self.send_header('Access-Control-Allow-Headers','Content-Type, X-CSRF-Token')
                    self.send_header('Vary','Origin')
                    self.send_header('Cache-Control','no-store')
                    self.send_header('Content-Length','0')
                    self.end_headers()
                    return
                if self.command=='GET' and path=='/api/status':
                    statuses=app.store.status()
                    if isinstance(statuses,dict):
                        statuses=statuses.get('sources',[])
                    statuses=[{k:v for k,v in s.items() if k != 'path'} | {'id':s.get('id',s.get('source'))} for s in statuses]
                    languages={'en':{'ready':app.ready,'error':app.index_error},
                               'ja':{'ready':app.japanese_ready,'error':app.japanese_error}}
                    return self.respond(200,{'application_id':APPLICATION_ID,'api_version':API_VERSION,'ready':app.ready,'sources':statuses,
                                             'languages':languages,'lookup_sources':list(LOOKUP_SOURCE_LABELS),
                                             'timezone':TIMEZONE,'csrf_token':app.csrf,'error':app.index_error})
                if path == '/api/lookup' and self.command == 'POST':
                    body = self.body()
                    lang = body.get('lang', q.get('lang',['auto'])[0])
                    return self.respond(200,{'entry':app.lookup(body.get('word'),self.lookup_source(body),lang)})
                if path == '/api/ja/image' and self.command == 'GET':
                    from japanese_images import read_image
                    image, mime = read_image(q.get('dictionary',[''])[0], q.get('path',[''])[0], app.base)
                    return self.respond(200,image,mime)
                if path.startswith('/api/'):
                    lang=notebook_language(q.get('lang',['en'])[0])
                    book=app.books[lang]
                if self.command=='GET' and path=='/api/days':
                    return self.respond(200,{'days':book.days(lookup_source=q.get('lookup_source',[None])[0])})
                if self.command=='GET' and path=='/api/entries':
                    return self.respond(200,{'entries':book.entries(q.get('date',[None])[0],q.get('q',[''])[0],lookup_source=q.get('lookup_source',[None])[0])})
                if self.command=='GET' and path=='/api/trash':
                    return self.respond(200,{'entries':book.trash(lookup_source=q.get('lookup_source',[None])[0])})
                action = re.fullmatch(r'/api/entries/(\d+)/(delete|restore)',path)
                if self.command=='POST' and action:
                    ident, operation = int(action[1]), action[2]
                    body = self.body()
                    if operation=='delete':
                        return self.respond(200,book.delete(ident,body.get('all_dates',False)))
                    return self.respond(200,book.restore(ident))
                if self.command=='PATCH' and path.startswith('/api/entries/'):
                    ident=int(path.rsplit('/',1)[-1])
                    return self.respond(200,{'entry':book.update_notes(ident,self.body().get('notes'))})
                if self.command=='GET' and path=='/api/export':
                    date=safe_date(q.get('date',[''])[0]);fmt=q.get('format',['md'])[0]
                    source=q.get('lookup_source',[None])[0]
                    rows=book.entries(date,lookup_source=source)
                    prefix='vocabulary-ja' if lang=='ja' else 'vocabulary'
                    filename=f'{prefix}-{date}' + (f'-{source}' if source else '')
                    if fmt=='json':
                        document={'date':date,'timezone':TIMEZONE,'entries':rows}
                        if lang=='ja':
                            document['lang']='ja'
                        if source:
                            document['lookup_source']=source
                        return self.respond(200,document,filename=filename+'.json')
                    if fmt=='md':
                        return self.respond(200,markdown(rows,date,lookup_source=source,language=lang),'text/markdown; charset=utf-8',filename+'.md')
                    raise ValueError('Choose Markdown or JSON for the export.')
                if self.command=='GET' and path in ('/','/index.html','/app.js','/style.css','/static/app.js','/static/style.css'):
                    name='index.html' if path=='/' else path.rsplit('/',1)[-1]
                    file=app.base/'static'/name
                    return self.respond(200,file.read_bytes(),(mimetypes.guess_type(name)[0] or 'text/plain')+'; charset=utf-8')
                return self.respond(404,{'error':'Page not found.'})
            except (ValueError,TypeError,json.JSONDecodeError) as exc:
                return self.respond(400,{'error':str(exc)})
            except LookupError as exc:
                return self.respond(404,{'error':str(exc).strip("'")})
            except DictionaryError as exc:
                return self.respond(503,{'error':str(exc)})
            except RuntimeError:
                return self.respond(503,{'error':'Could not read the dictionary. Check its file and local index, then restart.'})
            except Exception:
                return self.respond(500,{'error':'Could not read or save the entry. Check the dictionary paths and available disk space.'})

        do_GET=dispatch
        do_POST=dispatch
        do_PATCH=dispatch
        do_OPTIONS=dispatch
    return Handler


def watch_parent(server, parent_pid, stopped):
    """Exit an owned helper if Zotero crashes, without touching any other PID."""
    while not stopped.wait(2):
        try:
            os.kill(parent_pid, 0)
        except ProcessLookupError:
            server.shutdown()
            return
        except PermissionError:
            pass  # The process still exists.


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--port',type=int,default=8774)
    p.add_argument('--open',action='store_true')
    p.add_argument('--parent-pid',type=int,help='Exit when the owning Zotero process exits')
    p.add_argument('--notebook-root',type=Path,help='Separate vocabulary storage for isolated development tests')
    args=p.parse_args()
    if args.parent_pid is not None and args.parent_pid<=1:
        p.error('--parent-pid must be greater than 1')
    if args.open:
        # Word or Zotero may already have started this same notebook.
        url=f'http://127.0.0.1:{args.port}/'
        try:
            with build_opener(ProxyHandler({})).open(url+'api/status',timeout=1.5) as response:
                existing=json.load(response)
        except (OSError,ValueError):
            existing=None
        if isinstance(existing,dict) and existing.get('application_id')==APPLICATION_ID:
            import webbrowser
            webbrowser.open(url)
            return
    app=Application(notebook_base=args.notebook_root)
    server=ThreadingHTTPServer(('127.0.0.1',args.port),handler(app))
    stopped=threading.Event()
    if args.parent_pid:
        threading.Thread(target=watch_parent,args=(server,args.parent_pid,stopped),daemon=True).start()
    threading.Thread(target=app.initialize,daemon=True).start()
    threading.Thread(target=app.initialize_japanese,daemon=True).start()
    print(f'Pick Up Words Anywhere is running at http://127.0.0.1:{args.port}/',flush=True)
    if args.open:
        import webbrowser
        threading.Timer(1,lambda:webbrowser.open(f'http://127.0.0.1:{args.port}/')).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stopped.set()
        server.server_close()


if __name__=='__main__':
    main()
