"""How much Claude should think about a command: fast for everyday things, more for hard ones.

"Pause the video" must be instant, while "draw a castle" turns out much better with a few more
seconds of thought. The choice is made here, locally and at once, from the words in the command.
"""

from __future__ import annotations

import re

# The user asks for it.
CAREFUL = re.compile(
    r"\btänk (?:noga|ordentligt|efter|länge|igenom)|\bta (?:god )?tid på dig|\bvar noggrann|"
    r"\bthink (?:hard|carefully|it through|about it)|\btake your time|\bbe (?:careful|thorough)\b")

HARD = re.compile(
    # drawing and making things
    r"\b(?:rita|måla|skissa|teckna|designa|redigera|draw|paint|sketch|doodle|design|edit)\b|"
    # puzzles and analysis
    r"\b(?:lös|lösa|räkna ut|analysera|jämför|sammanfatta|planera|felsök|"
    r"solve|work out|figure out|analy[sz]e|compare|summari[sz]e|plan|troubleshoot)\b|"
    r"\b(?:sudoku|korsord|crossword|wordle|pussel|puzzle)|"
    r"\b(?:mot (?:en )?(?:bot|dator)\w*|against (?:a |the )?(?:bot|computer))|"
    # many items, tables and forms
    r"\b(?:sortera|organisera|städa upp|sort|organi[sz]e|clean up)\b|"
    r"\b(?:alla (?:mina|de|dem|dom)|allihop|varenda|all (?:my|of|the)|every|each)\b|"
    r"\balla (?:\w+ )?(?:videor|videorna|videos|filer|mejl|mail|bilder|flikar)\b|"
    r"\b(?:fyll i|fylla i|fill (?:in|out)|formulär|kalkylark|spreadsheet|excel|google (?:sheets|kalkylark))\b|"
    # the last try went wrong
    r"\b(?:det (?:funkade|fungerade|gick) inte|försök igen|det (?:blev|är|var) fel|"
    r"(?:that )?didn't work|try again|that's (?:wrong|not right))\b")

THEN = re.compile(r"\b(?:och )?(?:sen|sedan|därefter|efter det)\b|\b(?:and )?(?:then|after that)\b")


def effort_for(text: str, setting: str = "auto") -> str:
    """The effort level for one command. setting: "auto", or a fixed level that always wins."""
    if setting != "auto":
        return setting
    t = " ".join(text.lower().replace("’", "'").split())
    if CAREFUL.search(t):
        return "high"
    if HARD.search(t) or len(THEN.findall(t)) >= 2 or len(t.split()) > 35:
        return "medium"
    return "low"
