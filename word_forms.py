"""Resolve inflected queries only when the local dictionary supplies evidence.

An isolated selected word cannot establish its contextual part of speech. Exact
lexical entries and explicitly named plural-only senses therefore win over
inflection aliases. HTML is parsed as data; no scripts or links are executed.
"""
import re
import unicodedata

from bs4 import BeautifulSoup, Tag

from dictionary_store import DictionaryError
from notebook import normalize_word


_EXCLUDED = {'idioms', 'idiom-g', 'idmg', 'phrasal_verbs', 'phrasal_verb', 'pv-g'}


def _text(node, remove=''):
    if node is None:
        return ''
    fragment=BeautifulSoup(str(node),'html.parser')
    for item in fragment.select('script,style,audio,svg'+(','+remove if remove else '')):
        item.decompose()
    return re.sub(r'\s+',' ',fragment.get_text('',strip=False).replace('\u200b','')).strip()


def _key(value):
    return unicodedata.normalize('NFKC',value).casefold().strip().replace('\u200b','')


def _head(value):
    try:
        return normalize_word(value)
    except ValueError:
        return ''


def _units(source, records):
    result=[]
    for record in records:
        soup=BeautifulSoup(record['html'],'html.parser')
        roots=(soup.select('.oald-entry-root .entry') or soup.select('.entry')) if source=='oxford' else soup.select('.cobuild')
        for root in roots:
            head=_head(_text(root.select_one('.headword'),'.hm,.homnum,.homograph,.rend-sup'))
            if head:
                result.append({'record':record,'root':root,'head':head,'source':source})
    return result


def _senses(unit):
    root=unit['root']
    result=[]
    for sense in root.select('.sense'):
        if sense.find_parent(class_='sense') is not None:
            continue
        if any(_EXCLUDED.intersection(p.get('class',[])) for p in sense.parents
               if isinstance(p,Tag) and p is not root):
            continue
        result.append(sense)
    return result


def _cobuild_form_statement(node):
    text=_text(node,'.tips,.rend-sup').casefold()
    return bool(re.search(r'\bis (?:the )?.*\b(?:plural|past tense|past participle|present participle|singular) (?:form )?of\b',text))


def _lexical(unit):
    for sense in _senses(unit):
        definition=sense.select_one('.def')
        if definition and _text(definition):
            if unit['source']!='cobuild' or not _cobuild_form_statement(definition):
                return True
    return False


def _case_conflict(unit, query):
    head=unit['head'];node=unit['root'].select_one('.headword')
    is_title=node and node.get('title')=='y'
    is_acronym=len(head)>1 and head.isupper()
    return _key(head)==_key(query) and (is_title or is_acronym) and head!=query


def _independent_entries(units, query):
    return [unit for unit in units if _key(unit['head']) == _key(query)
            and _lexical(unit) and not _case_conflict(unit, query)]


def _noun_header_plural(unit, query):
    if unit['source']!='oxford' or 'noun' not in _text(unit['root'].select_one('.webtop .pos,.top-g .pos')):
        return False
    return any(_key(_text(n))==_key(query)
               for n in unit['root'].select('.top-container .inflections .inflected_form'))


def _records(units):
    result=[]
    for unit in units:
        html=str(unit['root'])
        if unit['source']=='cobuild':
            soup=BeautifulSoup(unit['record']['html'],'html.parser')
            # COBUILD's word-level collocation column is a sibling of its
            # main definition root. Preserve it when its entry is unambiguous.
            heads={_key(_text(n,'.rend-sup')) for n in soup.select('.cobuild > .headword')}
            if heads=={_key(unit['head'])}:
                html+=''.join(str(n) for n in soup.select('.collocation'))
        result.append(unit['record'] | {'headword':unit['head'],'html':html})
    return result


def _named_phrase_units(source, records, query):
    """Locate a dictionary-named phrase without borrowing the parent's sense."""
    if source!='oxford':
        return []
    result=[]
    for record in records:
        names={_key(query)} | {_key(value) for value in record.get('lookup_chain',[])}
        soup=BeautifulSoup(record['html'],'html.parser')
        for group in soup.select('.idm-g,.pv-g'):
            heading=group.select_one('.webtop .idm,.webtop .pv')
            name=_head(_text(heading))
            if not name or _key(name) not in names or not group.select_one('.sense .def'):
                continue
            fragment=BeautifulSoup(str(group),'html.parser')
            root=fragment.select_one('.idm-g,.pv-g')
            root['class']=['entry']
            root.select_one('.webtop .idm,.webtop .pv')['class']=['headword']
            result.append({'record':record,'root':root,'head':name,'source':source})
    return result


def _plural_lexical_units(units, query):
    """Retain a named plural-only subentry, not an entire synonym target."""
    chosen=[]
    for unit in units:
        if unit['source']!='oxford':
            continue
        matching=[]
        for sense in _senses(unit):
            named=any(_key(_text(n))==_key(query) for n in sense.select('.variants[type="alt"] .v'))
            if named and any('plural' in _text(n).casefold() for n in sense.select('.grammar')):
                matching.append(sense)
        if not matching:
            continue
        root=BeautifulSoup(str(unit['root']),'html.parser').select_one('.entry')
        # Keep the exact marked senses in source order. Do not lend a singular
        # headword's pronunciation to this separately named plural form.
        for node in root.select('.senses_multiple,.sense_single,.idioms,.idiom-g,.idmg,.pv-g,.phrasal_verbs'):
            node.decompose()
        for node in root.select('.phonetics,.inflections,.verb_forms_table'):
            node.decompose()
        root.select_one('.headword').string=query
        for sense in matching:
            root.append(BeautifulSoup(str(sense),'html.parser'))
        chosen.append(unit | {'head':query,'root':root})
    return chosen


def _labels_from_description(description):
    text=description.casefold()
    labels=[]
    for pattern,label in [(r'\bplural\b','plural'),
                          (r'\b(?:3rd|third) person singular\b','third-person singular'),
                          (r'\bpast tense\b','past tense'),
                          (r'\bpast participle\b','past participle'),
                          (r'\bpresent participle\b','present participle')]:
        if re.search(pattern,text):labels.append(label)
    return labels


def _form_details(unit, query):
    """Return the inflection evidence and only the types the source identifies."""
    root=unit['root'];evidence=[];labels=[]
    if unit['source']=='oxford':
        for row in root.select('.top-container .verb_forms_table tr[form]'):
            kind=row.get('form')
            if kind not in {'root','thirdps','past','pastpart','prespart'}:
                continue
            value=_text(row.select_one('td.verb_form'),'.vf_prefix')
            if _key(query) in {_key(part) for part in re.split(r'[/,;]',value)}:
                evidence.append(f'oxford: {unit["head"]} verb_forms[{kind}] = {value}')
                labels.append({'root':'present tense','thirdps':'third-person singular','past':'past tense',
                               'pastpart':'past participle','prespart':'present participle'}[kind])
        for node in root.select('.inflections .inflected_form'):
            if node.find_parent(class_='entry') is not root:
                continue
            if any(_EXCLUDED.intersection(p.get('class',[])) for p in node.parents
                   if isinstance(p,Tag) and p is not root):
                continue
            value=_text(node)
            if _key(value)==_key(query):
                evidence.append(f'oxford: {unit["head"]} inflected_form = {value}')
                group=node.find_parent(class_='inflections')
                # Do not infer a noun plural just from -s, or confuse a mixed
                # comparative/superlative list with a labelled plural list.
                context=_text(group,'.phonetics,chn').casefold()
                if re.match(r'^\(?\s*plural\b',context):labels.append('plural')
    else:
        for node in root.select('.inflected_forms .orth'):
            if node.find_parent(class_='cobuild') is root and _key(_text(node))==_key(query):
                evidence.append(f'cobuild: {unit["head"]} Word forms ({node.get("title", "")}) = {_text(node)}')
                labels.extend(_labels_from_description(node.get('title','')))
    return evidence,list(dict.fromkeys(labels))


def _forms(unit, query):
    return _form_details(unit,query)[0]


def _derivation_details(unit, query):
    evidence=[];labels=[]
    if unit['source']=='cobuild':
        for form in unit['root'].select('.form.type-drv'):
            if form.find_parent(class_='cobuild') is not unit['root']:
                continue
            orth=form.select_one('.orth')
            if _key(_text(orth))!=_key(query):
                continue
            pos=_text(form.select_one('.pos'))
            evidence.append(f'cobuild: {unit["head"]} type-drv = {query}; pos = {pos or "unspecified"}')
            label=next((label for part,label in [('adjective','derived adjective'),('adverb','derived adverb'),
                         ('noun','derived noun'),('verb','derived verb')] if part in pos.casefold()),'derived form')
            labels.append(label)
    return evidence,list(dict.fromkeys(labels))


def _linked_from(unit, query):
    chain=unit['record'].get('lookup_chain',[])
    return len(chain)>1 and _key(chain[0])==_key(query)


def _related_alias_spelling(query, canonical):
    # This is only a conservative gate for following an *existing dictionary
    # alias*, never evidence that the query has a particular part of speech.
    q=_key(query);base=_key(canonical)
    if not re.fullmatch('[a-z]+',q) or not re.fullmatch('[a-z]+',base):
        return False
    if q.startswith(base) and q[len(base):] in {
            'able','ible','ably','ibly','ability','ibility','ly','ness',
            'ment','al','ity','ive','ous','er','or','ation','tion','sion'}:
        return True
    # The index also groups -ic forms under heads ending in -y or silent -e,
    # or the unchanged stem (cryptography, allophone, phonograph).
    for ending in ('ically','ical','ic'):
        if q.endswith(ending):
            stem = q[:-len(ending)]
            return len(stem) >= 3 and base in {stem, stem+'y', stem+'e', stem+'ic', stem+'ical'}
    return False


def _regular_plural(head, query):
    h=_key(head);q=_key(query)
    if not re.fullmatch('[a-z]+',h):
        return False
    form=h[:-1]+'ies' if re.search('[^aeiou]y$',h) else h+'es' if re.search('(s|x|z|ch|sh)$',h) else h+'s'
    return q==form


def _alias_plural(unit, query):
    record=unit['record']
    # Alias resolution alone may mean a synonym, not an inflection. For regular
    # noun plurals require both the actual alias chain and the regular relation.
    chain=record.get('lookup_chain',[])
    pos=_text(unit['root'].select_one('.webtop .pos,.top-g .pos'))
    return (unit['source']=='oxford' and 'noun' in pos and len(chain)>1
            and _key(chain[0])==_key(query) and _regular_plural(unit['head'],query))


def _reference_heads(units):
    targets=[]
    for unit in units:
        for sense in _senses(unit):
            if unit['source']=='oxford':
                nodes=sense.select('.xrefs[xt="ptof"] .xh,.xrefs[xt="ppof"] .xh,.xrefs[xt="plof"] .xh,.xrefs[xt="defat"] .xh')
            else:
                definition=sense.select_one('.def')
                nodes=definition.select('a.xr') if definition and _cobuild_form_statement(definition) else []
            for node in nodes:
                head=_head(_text(node,'.rend-sup'))
                if head and head not in targets:
                    targets.append(head)
    return targets


def _candidate_spellings(query):
    """Candidates are not decisions: every candidate needs dictionary proof."""
    q=_key(query)
    if not re.fullmatch('[a-z]+',q):
        return []
    candidates=[]
    if q.endswith('s'): candidates.append(q[:-1])
    if q.endswith('es'): candidates.append(q[:-2])
    if q.endswith('ies'): candidates.append(q[:-3]+'y')
    for suffix in ('ed','ing'):
        if q.endswith(suffix):
            stem=q[:-len(suffix)]
            candidates.extend([stem,stem+'e'])
            if len(stem)>2 and stem[-1]==stem[-2]: candidates.append(stem[:-1])
    if q.endswith('ied'): candidates.append(q[:-3]+'y')
    return list(dict.fromkeys(c for c in candidates if len(c)>1 and c!=q))


def resolve_word_form(word, store):
    query=normalize_word(word)
    cache={}
    def lookup(source,value):
        key=(source,_key(value))
        if key not in cache:
            cache[key]=store.lookup(source,value)
        return cache[key]
    def result(canonical,source,records,reason,evidence,labels=()):
        return {'word':canonical,'headword':canonical,'queried_form':query,
                'normalization':{'changed':_key(canonical)!=_key(query),'reason':reason,
                                 'from':query,'to':canonical,'evidence':evidence,
                                 'form_labels':list(dict.fromkeys(labels))},
                'source_id':source,'records':records}

    source='oxford';records=lookup(source,query)
    if not records:
        source='cobuild';records=lookup(source,query)
    units=_units(source,records)
    exact = _independent_entries(units, query)
    if exact:
        return result(exact[0]['head'],source,_records(exact),'exact_headword',
                      [f'{source}: independent lexical entry for {exact[0]["head"]}'])
    # Some dictionaries index “Mr.” or “Ph.D.” as explicit aliases of the
    # undotted spelling. Never choose among homographs or unrelated expansions.
    if query.endswith('.') and units and all(_linked_from(u,query) for u in units):
        heads = {u['head'] for u in units}
        if len(heads) == 1:
            head = next(iter(heads))
            if _key(head) == _key(query).replace('.', '') and any(_lexical(u) for u in units):
                return result(head,source,_records(units),'dictionary_redirect',
                              [f'{source}: explicit dictionary spelling {query} → {head}'],['dictionary redirect'])
    phrases=_named_phrase_units(source,records,query)
    if phrases:
        exact_phrases=[u for u in phrases if _key(u['head'])==_key(query)]
        phrases=exact_phrases or phrases
        if len({_key(u['head']) for u in phrases})==1:
            canonical=phrases[0]['head']
            reason='exact_headword' if _key(canonical)==_key(query) else 'dictionary_redirect'
            return result(canonical,source,_records(phrases),reason,
                          [f'oxford: explicitly named phrase subentry {canonical}'],['dictionary phrase'])
    # Do not stem a phrase word-by-word or choose a different synonym headword.
    if not re.fullmatch(r'[A-Za-z]+',query):
        if units and not any(_key(u['head'])==_key(query) for u in units):
            raise LookupError(f'The dictionary redirects “{query}” to another entry without a separate definition for this phrase. Look up the target headword.')
        return result(query,source,records,'unchanged',[])
    lexical_plural=_plural_lexical_units(units,query)
    heads={_key(u['head']) for u in units if _lexical(u)}
    confirmed_noun_plural=len(heads)==1 and any(_noun_header_plural(u,query) for u in units)
    if lexical_plural and not confirmed_noun_plural:
        return result(query,source,_records(lexical_plural),'ambiguous',
                      [f'{source}: {query} is explicitly named as a plural-only lexical sense; retain without context'],
                      ['plural-only form'])

    targets=_reference_heads(units)
    for target in targets:
        units.extend(_units(source,lookup(source,target)))
    # Missing aliases can be recovered using a small spelling candidate set,
    # but only an explicit inflection table can approve such a candidate.
    if not records or (units and all(_case_conflict(u,query) for u in units)):
        for candidate_source in ('oxford','cobuild'):
            candidate_units=[]
            for candidate in _candidate_spellings(query):
                candidate_units.extend(_units(candidate_source,lookup(candidate_source,candidate)))
            supported=[u for u in candidate_units if _forms(u,query)]
            if supported:
                source=candidate_source;units=candidate_units;break
    matches={}
    for unit in units:
        if _key(unit['head'])==_key(query) or not _lexical(unit):
            continue
        evidence,labels=_form_details(unit,query)
        derivation,derived_labels=_derivation_details(unit,query)
        evidence+=derivation;labels+=derived_labels
        if not evidence and _alias_plural(unit,query):
            evidence=[f'oxford: dictionary alias {query} → {unit["head"]}, regular noun plural']
            labels=['plural']
        # A COBUILD form-only stub explicitly names the base form, even when
        # that base's form list omits an irregular tense or participle.
        if not evidence and source=='cobuild' and unit['head'] in targets:
            evidence=[f'cobuild: form-only definition explicitly refers {query} to {unit["head"]}']
            labels=[label for original in units if _key(original['head'])==_key(query)
                    for sense in _senses(original)
                    for label in _labels_from_description(_text(sense.select_one('.def')))]
        if evidence:
            match=matches.setdefault(_key(unit['head']),{'head':unit['head'],'evidence':[],'labels':[],'derived':False})
            match['evidence'].extend(evidence);match['labels'].extend(labels)
            match['derived']=match['derived'] or bool(derivation)
    if len(matches)==1:
        selected=next(iter(matches.values()));canonical=selected['head']
        canonical_units=_units(source,lookup(source,canonical))
        canonical_units=[u for u in canonical_units if _key(u['head'])==_key(canonical) and _lexical(u)]
        reason='dictionary_derivation' if selected['derived'] else 'dictionary_inflection'
        return result(canonical,source,_records(canonical_units),reason,
                      list(dict.fromkeys(selected['evidence'])),selected['labels'])
    if len(matches)>1:
        names=', '.join(m['head'] for m in matches.values())
        raise LookupError(f'The dictionary lists several possible base forms for “{query}” ({names}). Look up the one that fits your context.')
    # A remaining alias must not put the parent's definitions/pronunciation
    # under the query's name. Follow only one explicit, closely related alias,
    # and identify it as a redirect rather than inventing morphological facts.
    if source == 'oxford' and records and all(
            len(r.get('lookup_chain', [])) > 1 and _key(r['lookup_chain'][0]) == _key(query)
            for r in records):
        # An independent COBUILD entry gives the selected form its own POS
        # and definition. Its inflection-only stubs cannot outrank Oxford.
        try:
            secondary = lookup('cobuild', query)
        except DictionaryError:
            # A missing or broken optional record must not block a usable Oxford alias.
            secondary = []
        exact = _independent_entries(_units('cobuild', secondary), query)
        if exact:
            return result(exact[0]['head'], 'cobuild', _records(exact), 'exact_headword',
                          [f'cobuild: independent lexical entry for {exact[0]["head"]}'])
    lexical=[u for u in units if _lexical(u)]
    heads={_key(u['head']) for u in lexical}
    if lexical and len(heads)==1 and all(_linked_from(u,query) for u in lexical):
        canonical=lexical[0]['head']
        if (all(_key(r['headword']) == _key(canonical) for r in records)
                and _related_alias_spelling(query,canonical)):
            return result(canonical,source,_records(lexical),'dictionary_redirect',
                          [f'{source}: explicit dictionary alias {query} → {canonical}; no explicit form-type label'],
                          ['dictionary redirect'])
    own=[u for u in units if _key(u['head'])==_key(query) and not _case_conflict(u,query)]
    if units and not own:
        targets=', '.join(dict.fromkeys(u['head'] for u in units))
        raise LookupError(f'The dictionary redirects “{query}” to “{targets}” without confirming a word-form relationship. Look up the target headword.')
    return result(query,source,_records(own) if own else records,'unchanged',[])
