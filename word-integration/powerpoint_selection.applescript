-- A PowerPoint macOS Service can receive a whole shape even when only a word
-- is highlighted. Ask the active window for its text selection directly.
use framework "Foundation"
use scripting additions

if application id "com.microsoft.Powerpoint" is not running then error "Open PowerPoint first." number -2700
tell application id "com.microsoft.Powerpoint"
	if (count of document windows) is 0 then error "Open a presentation in PowerPoint first." number -2700
	if (selection type of selection of active window) is not selection type text then error "Highlight a word in a text box." number -2700
	set selectedLength to text length of text range of selection of active window
	if selectedLength < 1 then error "Highlight a word or phrase at the insertion point." number -2700
	-- PowerPoint lengths can count UTF-16 units (two for a supplementary character).
	if selectedLength > 240 then error "Select a word or phrase of up to 120 characters." number -2700
	set selectedText to content of text range of selection of active window
end tell

if selectedText is missing value or selectedText is "" then error "No highlighted text was found. Select the word again." number -2700
set utf16Length to ((current application's NSString's stringWithString:selectedText)'s |length|()) as integer
if utf16Length is not selectedLength and (count characters of selectedText) is not selectedLength then error "The returned text does not match the selection length. Select the word again." number -2700
if selectedText contains return or selectedText contains linefeed then error "Select a word or phrase on a single line." number -2700
return selectedText
