"""English rule text -> compiled rule (Rule Language §1.7).

Built from the published conventions, not from example wording:
  1. protect quoted values, parentheses, lists and "X or more/less";
  2. read the outcome from its fixed words (approve/hold/decline, reason, freeze, stop);
  3. cut the outcome away; what is left is the condition;
  4. split the condition on its grouping words (both/either/all of these/any one of these/
     N things/it is not the case that/and/or/commas) into leaves;
  5. classify each leaf: comparison (operator + typed value) + fact. Features are found by
     their attributes in the keyword table (event types, shared key, window, aggregate,
     filter, whether the current event counts), so any wording that states them works.
parse_rule() returns None only when no outcome can be read; an unreadable leaf becomes a
fact outside the keyword table, which reads as missing.
"""
import re

from .features import FEATURES, OUT

UNDEFINED = "undefined"
REASONS = [("account takeover", "ACCOUNT_TAKEOVER"), ("mule activity", "MULE_ACTIVITY"),
           ("social engineering scam", "SOCIAL_ENGINEERING_SCAM"),
           ("card testing", "CARD_TESTING"), ("dormant reactivation", "DORMANT_REACTIVATION"),
           ("no fraud reason", "NONE")]
REASON_RE = "|".join(p for p, _ in REASONS[:-1])
NUM = r"-?\d+"


# ============================================================ text preparation
class Text:
    def __init__(self, raw):
        s = raw.replace("’", "'").replace("‘", "'")
        s = s.replace("“", '"').replace("”", '"')
        self.strings = []
        s = re.sub(r'"([^"]*)"', self._quote, s)
        s = s.lower()
        s = re.sub(r"\s+[—–]\s+|\s+-\s+", ", ", s)
        s = re.sub(r"\s+", " ", s).strip()
        self.s = s

    def _quote(self, m):
        self.strings.append(m.group(1))
        return f" ⟦q{len(self.strings) - 1}⟧ "


# ============================================================ outcome
STOP_TRUE = (r"(?:don't|do not|dont|never)\s+(?:check|evaluate|look\s+at)\s+any\s+"
             r"(?:further|more|other|later)\s+rules?|check\s+no\s+(?:further|more)\s+rules?")
STOP_FALSE = r"(?:keep|continue|carry\s+on)\s+checking(?:\s+the\s+rest(?:\s+of\s+the\s+rules)?)?"


def _outcome(s):
    decisions = list(re.finditer(r"\b(approve|hold|decline)\b", s))
    if not decisions:
        return None
    pick = next((m for m in decisions if re.match(r"\s+(?:it|the|this|that)\b", s[m.end():])),
                decisions[0])
    decision = pick.group(1).upper()
    found = [(s.find(p), code) for p, code in REASONS if p in s]
    reason = min(found)[1] if found else "NONE"
    freeze = bool(re.search(r"\bfreez(?:e|es|ing)\b", s))
    stop = bool(re.search(STOP_TRUE, s))
    return {"decision": decision, "reason": reason, "freeze": freeze and decision == "DECLINE"}, stop


def _strip_outcome(s):
    subs = [
        r"(?:once|if|when|after)\s+(?:that|this|it|the\s+rule)\s+(?:matches|applies|fires|has\s+matched)\s*,?",
        r"[,;]?\s*(?:and\s+)?(?:then\s+)?(?:" + STOP_TRUE + "|" + STOP_FALSE + r")",
        r"[,;]?\s*(?:and\s+)?(?:then\s+)?(?:also\s+)?freez(?:e|ing)\s+(?:the|their|this|that)\s+account",
        r"[,;]?\s*(?:and\s+)?(?:then\s+)?(?:we\s+should\s+|you\s+should\s+|should\s+|we\s+)?"
        r"(?:approve|hold|decline)\b(?:\s+(?:it|the\s+\w+|this\s+\w+|that\s+\w+))?"
        r"(?:\s+for\s+(?:the\s+)?(?:analysts?|review)(?:\s+to\s+review)?)?",
        r"[,;]?\s*(?:as\s+(?:an?\s+)?|for\s+|with\s+(?:the\s+)?reason\s+)(?:" + REASON_RE + r")",
        r"[,;]?\s*(?:" + REASON_RE + r")",
        r"[,;]?\s*with\s+no\s+fraud\s+reason",
    ]
    for pattern in subs:
        s = re.sub(pattern, " ", s)
    parts = [p.strip(" ,;:") for p in re.split(r"\.(?:\s|$)", s)]
    parts = [p for p in parts if re.sub(r"\b(?:then|and|so|in\s+that\s+case|otherwise)\b", "",
                                        p).strip(" ,;:")]
    s = " and ".join(parts)
    s = re.sub(r"\s+", " ", s).strip(" ,;:.")
    s = re.sub(r"^(?:and\s+|then\s+)*(?:only\s+)?(?:if|when|whenever|provided\s+that|in\s+case|"
               r"in\s+the\s+case\s+that|as\s+soon\s+as)\b\s*", "", s)
    s = re.sub(r"[\s,;:]*(?:\bthen\b)?[\s,;:.]*$", "", s)
    return s.strip()


# ============================================================ condition structure
class Cond:
    def __init__(self, text):
        self.t = text
        self.parens = []
        self.lists = []

    def protect(self):
        s = self.t
        # list heads said with "must": "all of these must hold before you :" / "both of these must be true:"
        s = re.sub(r"\b(all|both|any(?:\s+one)?|one|each)\s+of\s+(these|the\s+following)\s+(?:must|should|need\s+to)"
                   r"(?:\s+all)?(?:\s+(?:be\s+true|hold|apply|be\s+met))?(?:\s+before\s+you)?\s*:",
                   lambda m: ("all" if m.group(1) in ("all", "both", "each") else "any one") + " of these are true:", s)
        # back-reference left after a two-sentence outcome: "... and when that is so"
        s = re.sub(r"(?:,?\s*\band)?\s*\b(?:when|if|while|whenever)\s+(?:that|this|it|so)\s+(?:is\s+so|holds|"
                   r"is\s+the\s+case|is\s+true|happens)\b\s*,?", " ", s)
        s = re.sub(r"(?:is\s+|are\s+)?(?:missing\s+or\s+null|null\s+or\s+missing)", " missingornull ", s)
        # keyword-table style relative clauses: "logins ... whose success is false, whose time is in the ..."
        s = re.sub(r"\bwhose\s+success\s+(?:is|was)\s+(?:false|not\s+true)\b", " failed ", s)
        s = re.sub(r"\bwhose\s+success\s+(?:is|was)\s+true\b", " successful ", s)
        s = re.sub(r",?\s*\bwhose\s+amount\s+(?:is|was)\s+", " worth ", s)
        s = re.sub(r"\b(city|place|area|town)\s+or\s+(district|city|area|town)\b", r"\1/\2", s)
        s = re.sub(r"\bis\s+not\s+one\s+of\b", "is none of", s)
        s = re.sub(r",?\s*\bwhose\s+(?:time|timestamp)\s+(?:is|was|falls)\s+", " ", s)
        s = re.sub(r",?\s*\b(?:when|at\s+the\s+time)\s+(?:this|the\s+current)\s+(?:event|one|payment|transfer)"
                   r"\s+(?:happened|happens|took\s+place|occurred)\s*,?|,?\s*\bat\s+the\s+time\s+of\s+"
                   r"(?:this|the\s+current)\s+(?:event|one)\s*,?", _aside(" "), s)
        s = re.sub(r",?\s*\b(?:not\s+counting|excluding|without\s+counting|leaving\s+out)\s+"
                   r"(?:this|the\s+current)(?:\s+(?:one|event|payment|transfer|cash-?\s?out))?\s*,?",
                   _aside(" excludingthisone "), s)
        s = re.sub(r",?\s*\b(?:including|counting|together\s+with|as\s+well\s+as|plus)\s+"
                   r"(?:this|the\s+current)(?:\s+(?:one|event|payment|transfer|cash-?\s?out|card\s+payment))?"
                   r"(?:\s+(?:itself|too|as\s+well))?\s*,?|,?\s*\b(?:with\s+)?this\s+(?:one|event|payment|transfer|"
                   r"cash-?\s?out|card\s+payment|bill\s+payment|login)\s+(?:included|counted|also\s+counted|"
                   r"also\s+counts|also\s+counting|counts\s+too|counting)\s*,?", _aside(" includingthisone "), s)
        s = re.sub(r",?\s*\b(?:rounded\s+down|whole\s+minutes\s+rounded\s+down|both\s+ends\s+(?:of\s+the\s+window\s+)?"
                   r"included|counted\s+on\s+a\s+calendar\s+in\s+dhaka|on\s+a\s+calendar\s+in\s+dhaka|"
                   r"by\s+the\s+dhaka\s+clock)\b\s*,?", _aside(" "), s)
        s = re.sub(r",?\s*\bthe\s+current\s+(?:one|event|payment|transfer|cash-?\s?out|card\s+payment|bill\s+payment)"
                   r"\s+(?:included|counted|counting|also\s+counting)\s*,?", _aside(" includingthisone "), s)
        s = re.sub(r"\b(that|who|which)\s+(?:paid|sent\s+money\s+to)\s+(the\s+same\s+payee|this\s+payee|the\s+payee)",
                   r"\1 sent transfers to \2", s)
        s = re.sub(r"\(\s*,?\s*\)", " ", s)  # parentheses left empty by a dropped aside
        s = re.sub(r"\s+or\s+(?:more|greater|higher|older|above)\b", " ormore", s)
        s = re.sub(r"\s+or\s+(?:less|fewer|lower|younger|below)\b", " orless", s)
        s = re.sub(r"\(([^()]*)\)", self._paren, s)
        # empty groups and lists, said with what they give
        s = re.sub(r"all\s+of\s+an\s+empty\s+list\s+of\s+conditions[^,.;]*"
                   r"(?:,\s*which\s+is\s+always\s+true)?", " ⟦t⟧ ", s)
        s = re.sub(r"(?:any|any\s+one|one)\s+of\s+an\s+empty\s+list\s+of\s+conditions[^,.;]*"
                   r"(?:,\s*which\s+is\s+never\s+true)?", " ⟦f⟧ ", s)
        s = re.sub(r"\b(contains\s+any|(?:is\s+)?none|(?:is\s+)?one)\s+of\s+(?:these\s*:?\s*)?an\s+empty"
                   r"\s+list(?:\s+of\s+\w+)?(?:\s*,\s*which\s+is\s+(?:always|never)\s+(?:true|false))?",
                   lambda m: f" {_list_op(m.group(1))} {self._list([])} ", s)
        item = (r"(?:the\s+number\s+" + NUM + r"|the\s+string\s+⟦q\d+⟧|⟦q\d+⟧|" + NUM
                + r"|true|false|null|" + ENUM_WORDS + ")")
        s = re.sub(r"\b(contains\s+any|(?:is\s+|are\s+)?none|(?:is\s+|are\s+)?one)\s+of\b\s*"
                   r"(?:these|the\s+following)?(?:\s+(?:values|words|strings|phrases|items|"
                   r"countries|categories))?(?:\s*,\s*ignoring\s+case)?\s*:?\s*"
                   r"(" + item + r"(?:\s*(?:,\s*(?:and\s+|or\s+)?|\s+and\s+|\s+or\s+)" + item + r")*)",
                   self._list_sub, s)
        s = re.sub(r"\b(?:event|it|this)\s+is\s+(one|none)\s+of(?:\s+these)?\s*:?\s*((?:an?\s+)?" + _TYPE
                   + r"(?:\s*(?:,\s*(?:or\s+|and\s+)?|\s+or\s+|\s+and\s+)(?:an?\s+)?" + _TYPE + r")*)",
                   self._type_list, s)
        s = re.sub(r"\bon\s+top\s+of\s+(?:both\s+of\s+|all\s+of\s+)?(?:those|these|that|them|this)"
                   r"(?:\s+(?:two|three))?\s*,?", " ", s)
        s = re.sub(r"\bas\s+well\s+as\b|\band\s+also\b|\bplus\b", " and ", s)
        # verb forms of event-type lists: "logged in or made transfers" -> "logins/transfers"
        s = re.sub(r"\b(?:logged\s+in|made\s+logins?)\s+(?:or|and)\s+(?:(?:made\s+|did\s+)?transfers?|transferred)\b|"
                   r"\btransferred\s+(?:or|and)\s+logged\s+in\b|\bmade\s+transfers?\s+(?:or|and)\s+logged\s+in\b",
                   " logins/transfers ", s)
        s = re.sub(_TYPE + r"(?:\s*(?:,|,?\s+or|,?\s+and)\s+(?:an?\s+)?" + _TYPE + r")+",
                   lambda m: re.sub(r"\s*(?:,|\bor\b|\band\b)\s*", "/", m.group(0)), s)
        self.t = s
        return self

    def _type_list(self, m):
        codes = []
        for word in re.split(r"\s*,\s*(?:or\s+|and\s+)?|\s+or\s+|\s+and\s+", m.group(2)):
            for etype, pattern in TYPE_PATTERNS:
                if re.search(pattern, word):
                    codes.append(etype)
                    break
        op = "isin" if m.group(1) == "one" else "notin"
        return f" the type of this event {op} {self._list(codes)} "

    def _paren(self, m):
        self.parens.append(m.group(1))
        return f" ⟦p{len(self.parens) - 1}⟧ "

    def _list(self, values):
        self.lists.append(values)
        return f"⟦l{len(self.lists) - 1}⟧"

    def _list_sub(self, m):
        op = _list_op(m.group(1))
        raw = re.findall(r"the\s+number\s+" + NUM + r"|the\s+string\s+⟦q\d+⟧|⟦q\d+⟧|"
                         + NUM + r"|true|false|null|" + ENUM_WORDS, m.group(2))
        return f" {op} {self._list(raw)} "


def _aside(replacement):
    """Drop an aside; keep a trailing comma unless the aside was wrapped in commas."""
    def sub(m):
        text = m.group(0)
        if text.rstrip().endswith(",") and not text.lstrip().startswith(","):
            return replacement + ", "
        return replacement
    return sub


def _list_op(word):
    word = word.strip()
    if word.startswith("contains"):
        return "containsany"
    return "notin" if "none" in word else "isin"


TOKEN_RE = re.compile(
    r"(?P<NOT>it\s+is\s+not\s+the\s+case\s+that|it's\s+not\s+the\s+case\s+that)"
    r"|(?P<ALL>all\s+of\s+(?:these|the\s+following)(?:\s+\w+)?(?:\s+(?:things|conditions))?"
    r"(?:\s+(?:are\s+true|hold|apply|are\s+met|come\s+together|at\s+once))?\s*:"
    r"|all\s+(?:two|three|four|five|six|\d+)\s+of\s+these(?:\s+(?:things|conditions))?"
    r"(?:\s+(?:are\s+true|hold|apply|are\s+met))?\s*:"
    r"|(?:two|three|four|five|six|\d+)\s+things(?:\s+(?:come\s+together|are\s+true|hold|apply|"
    r"at\s+once|are\s+met|happen))?(?:\s+at\s+once)?\s*:"
    r"|both\s+of\s+these(?:\s+(?:are\s+true|hold))?\s*:)"
    r"|(?P<ANY>(?:any\s+(?:one\s+)?|at\s+least\s+one\s+|one\s+)of\s+(?:these|the\s+following)"
    r"(?:\s+\w+)?(?:\s+(?:things|conditions))?(?:\s+(?:is\s+true|holds|applies|is\s+met))?\s*:"
    r"|either\s+of\s+these(?:\s+(?:is\s+true|holds))?\s*:)"
    r"|(?P<BOTH>\bboth\b)|(?P<EITHER>\beither\b)"
    r"|(?P<AND>\band\b)|(?P<OR>\bor\b)|(?P<SEP>[,;:])"
)


COMPARISON_HEAD_RE = re.compile(r"(?:is|are|was|were)\s+(?:-?\d|at\s+least|no\s+more|more\s+than|less\s+than|"
                                r"equal\s+to|not\s+equal|something\s+other|missingornull|isin|notin|none\s+of|one\s+of)")
WINDOW_HEAD_RE = re.compile(r"(?:in|within|during|over)\s+the\s+(?:last\s+|past\s+)?\d+\s+(?:minutes?|hours?)\b")
ASIDE_RE = re.compile(r"(?:includingthisone|excludingthisone|that\s+is|i\.e\.|in\s+other\s+words|"
                      r"(?:counted|measured|computed)\s+\w+(?:\s+\w+){0,4}|rounded\s+\w+)")


def _merge_asides(tokens):
    out = []
    for tok in tokens:
        if tok[0] == "LEAF" and (ASIDE_RE.fullmatch(tok[1]) or WINDOW_HEAD_RE.match(tok[1])
                                 or COMPARISON_HEAD_RE.match(tok[1])) and len(out) >= 2 \
                and out[-1][0] == "SEP" and out[-2][0] == "LEAF":
            out.pop()
            out[-1] = ("LEAF", out[-1][1] + " " + tok[1])
            continue
        out.append(tok)
    return out


def _tokens(s):
    return _merge_asides(_raw_tokens(s))


def _raw_tokens(s):
    out, pos = [], 0
    for m in TOKEN_RE.finditer(s):
        text = s[pos:m.start()].strip()
        if text:
            out.append(("LEAF", text))
        out.append((m.lastgroup, None))
        pos = m.end()
    text = s[pos:].strip()
    if text:
        out.append(("LEAF", text))
    return out


class Grammar:
    def __init__(self, tokens, leaf):
        self.toks = tokens
        self.i = 0
        self.leaf = leaf
        self.waiting = []  # conjunctions enclosing both/either groups still expect

    def peek(self, k=0):
        j = self.i + k
        return self.toks[j][0] if j < len(self.toks) else None

    def take(self):
        tok = self.toks[self.i]
        self.i += 1
        return tok

    def seps(self):
        """Consume separators; return 'and', 'or', ',' or None."""
        kind = None
        while self.peek() in ("SEP", "AND", "OR"):
            t = self.take()[0]
            if t in ("AND", "OR"):
                kind = t.lower()
            elif kind is None:
                kind = ","
        return kind

    def next_conj(self):
        """The conjunction of the separators ahead, without consuming them."""
        j, kind = self.i, None
        while j < len(self.toks) and self.toks[j][0] in ("SEP", "AND", "OR"):
            if self.toks[j][0] in ("AND", "OR"):
                kind = self.toks[j][0]
            j += 1
        return kind

    def sequence(self, force=None):
        items, conj = [self.item()], []
        while self.peek() in ("SEP", "AND", "OR"):
            # "either all of these: A, B, and C, or D": the ", or" closes the all-list
            ahead = self.next_conj()
            own = {"all": "and", "any": "or"}.get(force)
            # close the list only after it has used its own last connector ("A, B, and C, or D")
            if own and self.waiting and ahead == self.waiting[-1] and ahead.lower() != own and own in conj:
                break
            kind = self.seps()
            if self.peek() is None:
                break
            conj.append(kind)
            items.append(self.item())
        if force:
            return {force: items}
        if len(items) == 1:
            return items[0]
        return {"any": items} if set(conj) - {","} == {"or"} else {"all": items}

    def item(self):
        kind = self.peek()
        if kind is None:
            return {"all": []}
        if kind == "NOT":
            self.take()
            return {"not": self.item()}
        if kind == "ALL":
            self.take()
            return self.sequence("all")
        if kind == "ANY":
            self.take()
            return self.sequence("any")
        if kind in ("BOTH", "EITHER"):
            self.take()
            want = "AND" if kind == "BOTH" else "OR"
            self.waiting.append(want)
            items = [self.item()]
            while True:
                if self.peek() == want or (self.peek() == "SEP" and self.peek(1) == want):
                    self.seps()
                    items.append(self.item())
                elif self.peek() == "SEP" and self.peek(1) in ("LEAF", "NOT", "BOTH", "EITHER") \
                        and len(items) == 1:
                    self.take()
                    items.append(self.item())
                else:
                    break
            self.waiting.pop()
            return {"all" if kind == "BOTH" else "any": items}
        if kind == "LEAF":
            return self.leaf(self.take()[1])
        self.take()  # stray separator
        return self.item()


# ============================================================ leaves
ENUM_WORDS = (r"npsb|beftn|rtgs|internal|online|pos|students?|salaried|business|elderly|"
              r"expat[_ ]famil(?:y|ies)|general|fraud|legit|60\+|\d\d-\d\d")
_TYPE = (r"(?:transfers?|mfs\s+cash-?\s?outs?|cash-?\s?outs?|card\s+payments?|bill\s+payments?|"
         r"log-?\s?ins?|logins?|sim\s+swaps?|device\s+changes?|password\s+resets?)")
TYPE_PATTERNS = [
    ("MFS_CASHOUT", r"cash-?\s?outs?|cashouts?|\bmfs\b"),
    ("CARD_TXN", r"card\s+payments?|card\s+transactions?|card\s+charges?|paid\s+(?:with|by)\s+(?:the\s+)?card|"
                 r"uses?\s+of\s+(?:the\s+|this\s+)?card|times\s+(?:the|this)\s+card\s+was\s+used"),
    ("BILL_PAY", r"bill\s+payments?|\bbills?\b(?!er)|paid\s+(?:a\s+)?bills?"),
    ("TRANSFER", r"\btransfers?\b|\btransferred\b"),
    ("LOGIN", r"log-?\s?ins?\b|logins?\b|logged\s+in|log\s+in|sign-?\s?ins?\b|signed\s+in|logging\s+in"),
    ("SIM_SWAP", r"\bsim\b|swapped"),
    ("DEVICE_CHANGE", r"device\s+changes?|changed\s+(?:their\s+|the\s+|a\s+)?devices?|"
                      r"moved\s+(?:the\s+account\s+)?(?:from\s+\S+\s+)?to\s+a\s+new\s+device|"
                      r"switched\s+(?:to\s+a\s+new\s+)?devices?|new\s+device"),
    ("PASSWORD_RESET", r"password|\breset\b"),
]


class Leaf:
    """One comparison: find the operator/value, then the fact."""

    def __init__(self, text, cond, strings):
        self.cond = cond
        self.strings = strings
        self.raw = text
        self.t = re.sub(r"⟦p(\d+)⟧", lambda m: f"( {cond.parens[int(m.group(1))]} )", text)
        self.t = re.sub(r"\s+", " ", self.t).strip()

    # ---- values
    def value_of(self, token):
        token = token.strip()
        m = re.fullmatch(r"(?:the\s+string\s+)?⟦q(\d+)⟧", token)
        if m:
            return self.strings[int(m.group(1))]
        m = re.fullmatch(r"(?:the\s+number\s+)?(" + NUM + ")", token)
        if m:
            return int(m.group(1))
        return {"true": True, "false": False, "null": None}.get(token, token)

    def compile(self):
        t = self.t
        if t in ("⟦t⟧", "⟦f⟧"):
            return {"all": []} if t == "⟦t⟧" else {"any": []}
        self.window = None
        m = re.search(r"\b(?:in|during|over|within)\s+the\s+(?:last\s+|past\s+|previous\s+)?(\d+)\s+minutes?"
                      r"(?:\s+(?:before|leading\s+up\s+to|prior\s+to|preceding|up\s+to)\s+"
                      r"(?:this|the\s+current|it|now)(?:\s+(?:one|event|payment|transfer|transaction|"
                      r"cash-?\s?out|card\s+payment|bill\s+payment|login))?)?", t)
        if m:
            self.window = int(m.group(1))
            t = t[:m.start()] + " " + t[m.end():]
        self.filt_amount = None
        if re.search(r"\bcard\b", t):
            m = re.search(r"(?:\b(?:of|for|worth)\s+|\(\s*)(?:at\s+most\s+100|no\s+more\s+than\s+100|"
                          r"100(?:\s+taka)?\s+orless)(?:\s+taka)?\b", t)
            if m:
                self.filt_amount = "small"
                t = t[:m.start()] + " " + t[m.end():]
        if re.search(r"device", t):
            m = re.search(r"(?:\b(?:of|for|worth)\s+|\(\s*)(?:at\s+least\s+10000|10000(?:\s+taka)?\s+ormore)"
                          r"(?:\s+taka)?\b", t)
            if m:
                self.filt_amount = "big"
                t = t[:m.start()] + " " + t[m.end():]
        op, value, t = self.comparison(t)
        self.desc = re.sub(r"\s+", " ", t).strip()
        fact, op, value = self.fact(op, value)
        leaf = {"fact": fact, "op": op}
        if op != "is_missing":
            leaf["value"] = value
        else:
            leaf["value"] = None
        return leaf

    def comparison(self, t):
        V = (r"(the\s+number\s+" + NUM + r"|the\s+string\s+⟦q\d+⟧|⟦q\d+⟧|" + NUM
             + r"|true|false|null)")
        m = re.search(r"missingornull|(?:\bis\s+|\bare\s+)?(?:missing\s+or\s+null|null\s+or\s+missing)", t)
        if m:
            return "is_missing", None, t[:m.start()] + t[m.end():]
        m = re.search(r"\b(isin|notin|containsany)\s+⟦l(\d+)⟧", t)
        if m:
            op = {"isin": "in", "notin": "not_in", "containsany": "contains_any"}[m.group(1)]
            values = [self.value_of(v) for v in self.cond.lists[int(m.group(2))]]
            return op, values, t[:m.start()] + t[m.end():]
        m = re.search(r"\b(?:is|are|was|were)\s+(?:not\s+equal\s+to|something\s+other\s+than|"
                      r"different\s+from|other\s+than)\s+(?:an?\s+)?" + V[:-1] + "|" + ENUM_WORDS + ")", t)
        if m:
            return "neq", self.value_of(m.group(1)), t[:m.start()] + t[m.end():]
        m = re.search(V + r"((?:\s+(?!ormore\b|orless\b)[\w%'/-]+){0,3}?)\s+or(more|less)\b", t)
        if m:
            op = "gte" if m.group(3) == "more" else "lte"
            return op, self.value_of(m.group(1)), t[:m.start()] + " " + m.group(2) + " " + t[m.end():]
        for pattern, op in [(r"\b(?:at\s+least|no\s+less\s+than|not\s+less\s+than|a\s+minimum\s+of)\s+", "gte"),
                            (r"\b(?:no\s+more\s+than|at\s+most|not\s+more\s+than|a\s+maximum\s+of)\s+", "lte"),
                            (r"\b(?:more\s+than|greater\s+than|higher\s+than|larger\s+than|bigger\s+than)\s+", "gt"),
                            (r"\b(?:less\s+than|fewer\s+than|lower\s+than|smaller\s+than)\s+", "lt")]:
            m = re.search(pattern + V, t)
            if m:
                return op, self.value_of(m.group(1)), t[:m.start()] + " " + t[m.end():]
        m = re.search(r"\b(?:is\s+equal\s+to|equals|is\s+exactly|is|are|was|were|equal\s+to|of)\s+" + V
                      + r"(?![\w-])", t)
        if m:
            return "eq", self.value_of(m.group(1)), t[:m.start()] + " " + t[m.end():]
        m = re.search(r"\b(?:made|done|sent|happened|paid)\s+(?:in|at|from)\s+(⟦q\d+⟧)\s*$", t)
        if m:  # "this event was made in "Dhaka""
            return "eq", self.value_of(m.group(1)), t[:m.start()] + " made in " + t[m.end():]
        quoted = re.findall(r"(?:the\s+string\s+)?⟦q\d+⟧", t)
        if len(quoted) == 1:  # a quoted value with no comparison word: "used at the merchant "M-66""
            m = re.search(r"(?:the\s+string\s+)?⟦q\d+⟧", t)
            return "eq", self.value_of(m.group(0)), t[:m.start()] + " " + t[m.end():]
        return None, None, t

    # ---- facts
    def fact(self, op, value):
        d = self.desc
        if re.search(r"\b(?:risk|score|rating|probability|likelihood)\b", d):
            return UNDEFINED, op or "eq", value
        if re.search(r"beneficiar|(?:saved|added)\s+(?:this|the|that)\s+(?:payee|account)|"
                     r"added\s+as\s+a\s+(?:payee|beneficiary)", d) and re.search(r"minute", d):
            return "counterparty.mins_since_beneficiary_add", op, value
        if re.search(r"\bdays?\b", d) and re.search(r"first\s+(?:paid|seen|payment|sent|transfer)", d):
            return "counterparty.first_seen_days", op, value
        feature = self.feature()
        if feature:
            return feature, op, value
        return self.builtin_or_field(op, value)

    def types(self):
        d = self.desc
        if re.search(r"\boutgoing\b|money\s+out|payments?\s+out", d):
            return set(OUT)
        found = set()
        for etype, pattern in TYPE_PATTERNS:
            if re.search(pattern, d):
                found.add(etype)
        if "CARD_TXN" in found or "BILL_PAY" in found:
            pass
        return found

    def feature(self):
        d = self.desc
        types = self.types()
        if not types:
            if not (self.window is not None and re.search(r"different|distinct", d)):
                return None
            types = set()  # "different devices used by the same customer": matched on the rest
        cue = self.window is not None or re.search(
            r"number\s+of|how\s+many|\btimes\b|\bcount\b|\btotal\b|\bsum\b|added\s+up|combined|"
            r"altogether|largest|biggest|highest|maximum|\bmax\b|different|distinct|latest|"
            r"\blast\b|most\s+recent|previous|minutes?\s+ago|minutes?\s+since|minutes?\s+(?:have|has|had)\s+passed|"
            r"minutes\s+(?:have\s+)?elapsed|\bsince\b|already|\bmemo\b|\bmethod\b", d)
        if not cue:
            return None
        if types == {"TRANSFER"} and self.window is None and not re.search(
                r"number|times|count|total|sum|largest|biggest|highest|maximum|different|latest|"
                r"last|recent|previous|minutes|since|memo|already", d):
            return None
        want = {"types": types, "window": self.window}
        recent = re.search(r"latest|\blast\b|previous|earlier|most\s+recent|before\s+this", d)
        if "PASSWORD_RESET" in types and re.search(r"\b(?:done|made|carried\s+out|reset)\s+(?:by|through|via|using)\b", d):
            d = d + " method"
        if re.search(r"\bmemo\b|\bnote\b|\bmessage\b|\breference\b", d):
            if not recent:
                return None  # the current event's own memo
            want["agg"], want["field"] = "last", "memo"
        elif re.search(r"\bmethod\b|how\s+(?:the\s+)?password\s+was\s+reset|reset\s+(?:by|via|through)", d) \
                and "PASSWORD_RESET" in types and not re.search(r"minute", d):
            want["agg"], want["field"] = "last", "method"
        elif self.window is None and re.search(r"minute", d):
            want["agg"] = "mins_since"
        elif self.window is None and "DEVICE_CHANGE" in types:
            want["agg"], want["field"] = "last", "new_device_id"
        elif re.search(r"different|distinct", d):
            want["agg"] = "distinct"
            noun = re.search(r"(?:different|distinct)\s+(?:mfs\s+)?(\w+)", d)
            noun = noun.group(1) if noun else d
            if re.search(r"agents?", noun):
                want["field"] = "agent_id"
            elif re.search(r"devices?|phones?", noun):
                want["field"] = "device_id"
            elif re.search(r"customers?|people|persons?|users?", noun):
                want["field"] = "customer.id"
            else:
                want["field"] = "account_id"
        elif re.search(r"largest|biggest|highest|maximum|\bmax\b|single\s+largest", d):
            want["agg"] = "max"
        elif re.search(r"number\s+of|how\s+many|\btimes\b|\bcount\b", d):
            want["agg"] = "count"
        elif re.search(r"\btotal\b|\bsum\b|added\s+up|combined|altogether|\bamounts?\b|\btaka\b|worth", d):
            want["agg"] = "sum"
        else:
            want["agg"] = "count"
        if re.search(r"\bfail|unsuccessful|wrong\s+password|did\s+not\s+succeed|didn't\s+succeed|"
                     r"could\s+not\s+log|couldn't\s+log", d):
            want["filt"] = "failed"
        elif re.search(r"success|succeeded|worked", d) and "LOGIN" in types:
            want["filt"] = "success"
        elif self.filt_amount:
            want["filt"] = self.filt_amount
        elif re.search(r"never\s+(?:been\s+)?paid|new\s+payees?|first\s+time|not\s+paid\s+before|"
                       r"hadn't\s+paid|had\s+not\s+paid|haven't\s+paid|have\s+not\s+paid", d):
            want["filt"] = "newpayee"
        else:
            want["filt"] = None
        want["include"] = "includingthisone" in d
        keys = self.keys()
        found = _match_feature(want, keys)
        if found is None and (self.window is not None or recent):
            return UNDEFINED  # clearly a history feature, but not one the table defines
        return found

    def keys(self):
        d = self.desc
        found = []
        for key, pattern in [
            ("card", r"(?:same|this|that|the)\s+card\b|on\s+(?:the\s+)?card"),
            ("device", r"(?:same|this|that|the)\s+device|on\s+(?:the\s+)?device|from\s+(?:the\s+)?device"),
            ("payee", r"(?:same|this|that|the)\s+(?:payee|recipient)|payee\s+account|to\s+(?:the\s+)?same"),
            ("account", r"(?:same|this|that|the|their|its|own)\s+account|account's|from\s+the\s+account"),
            ("customer", r"customer|\bthey\b|\btheir\b|\bthem\b|this\s+person|\bthe\s+person\b|\bhe\b|\bshe\b"),
        ]:
            if re.search(pattern, d):
                found.append(key)
        return found

    def builtin_or_field(self, op, value):
        d = self.desc
        if isinstance(value, str) and value not in self.strings and not value.isupper():
            d = d + " " + value  # "is something other than a business customer"
        strings = isinstance(value, str) or (isinstance(value, list) and any(isinstance(v, str) for v in value))

        def boolean(fact, positive=True):
            if op is None:
                return fact, "eq", positive
            return fact, op, value

        # built-in facts
        if re.search(r"\bbalance\b|could\s+still\s+spend|can\s+still\s+spend|available|left\s+in\s+the\s+account", d):
            return "account.balance", op or "eq", value
        if re.search(r"percent|%|percentage", d):
            return "txn.amount_pct_of_monthly_avg", op or "eq", value
        if re.search(r"\bhour\b|o'clock|time\s+of\s+day", d):
            return "txn.hour", op or "eq", value
        if re.search(r"confirmed|fraudster|known\s+fraud", d):
            return boolean("counterparty.confirmed_fraud", not re.search(r"\bnot\b|n't\b|\bnever\b", d))
        if re.search(r"never\s+(?:been\s+)?paid|new\s+payee|payee\s+(?:is|was)\s+new|first\s+time|"
                     r"not\s+paid\s+before|hasn't\s+paid|has\s+not\s+paid|have\s+not\s+paid|haven't\s+paid|"
                     r"had\s+not\s+paid|hadn't\s+paid|paid\s+before|is\s+new\b|is\s+not\s+new\b|isn't\s+new\b|new\s+recipient", d):
            if re.search(r"date|first[\s_]seen", d) and op == "is_missing":
                return "event.counterparty.first_seen", op, value
            if isinstance(value, int) and not isinstance(value, bool) and re.search(r"\bdays?\b", d):
                return "counterparty.first_seen_days", op or "eq", value
            positive = not re.search(r"(?:already|has|have|had)\s+paid\s+(?:\w+\s+){0,3}before", d) \
                or re.search(r"never|not\s+paid|n't\s+paid", d)
            if re.search(r"\b(?:is|was)\s+not\s+new|\bisn't\s+new|\bnot\s+a\s+new", d):
                positive = False
            return boolean("counterparty.is_new", bool(positive))
        if (not strings or d.startswith("whether")) and re.search(r"home\s+(?:city|district|area|town|location|geo)|usual\s+(?:city|district|"
                                     r"place|area)|at\s+home|away\s+from\s+home|\bhome\b", d):
            away = re.search(r"away|outside|not\s+(?:in|at)|elsewhere|other\s+than|not\s+equal|differ|isn't|is\s+not", d)
            return boolean("txn.geo_is_home", not away)
        # event fields
        if re.search(r"\bage\b|\baged\b|years?\s+old|age\s+(?:band|group)", d) or \
                (op is None and re.search(r"60\+|\d\d-\d\d", d)):
            return self.enum_fact("event.customer.age_band", op, value, d)
        if re.search(r"opened|account\s+(?:is\s+)?(?:\w+\s+)?days?\s+old|account\s+age|age\s+of\s+the\s+account|"
                     r"days?\s+old", d):
            return "event.customer.account_age_days", op or "eq", value
        if re.search(r"last\s+active|inactive|dormant|last\s+activity|been\s+active|was\s+active", d):
            return "event.customer.last_active_days", op or "eq", value
        if re.search(r"average\s+monthly|monthly\s+average|per\s+month|a\s+month|monthly", d):
            return "event.customer.avg_monthly_out", op or "eq", value
        if re.search(r"\brail\b|sent\s+(?:by|via|over|through|on|using)|\b(?:npsb|beftn|rtgs)\b|"
                     r"internal(?:ly)?\b|within\s+the\s+bank|inside\s+the\s+bank", d) and \
                not re.search(r"merchant", d):
            return self.enum_fact("event.rail", op, value, d)
        if re.search(r"\bsegment\b|students?\b|salaried|business\s+customers?|\bis\s+an?\s+business\b|\bbusiness$|elderly|expat|"
                     r"general\s+customers?|older\s+customers?", d):
            return self.enum_fact("event.customer.segment", op, value, d)
        if re.search(r"online|point\s+of\s+sale|\bpos\b|entry\s+mode|in\s+person|in\s+a\s+shop|in\s+store|"
                     r"(?:way|how)\s+the\s+card\s+was\s+used", d):
            return self.enum_fact("event.entry_mode", op, value, d)
        if re.search(r"\bmemo\b|\bnote\b|\bmessage\b|\breference\b|wrote|description", d):
            return "event.memo", op or "eq", value
        if re.search(r"merchant", d):
            if re.search(r"country", d):
                return "event.merchant.country", op or "eq", value
            if re.search(r"categor|sells|kind\s+of|type\s+of", d):
                return "event.merchant.category", op or "eq", value
            return "event.merchant.id", op or "eq", value
        if re.search(r"bill(?:er)?\s+categor|kind\s+of\s+bill|type\s+of\s+bill|bill\s+(?:is|was)\s+for|bill", d):
            return "event.biller_category", op or "eq", value
        if re.search(r"saved\s+(?:as\s+(?:a|the)\s+)?payee|saved\s+payee|beneficiary|added\s+(?:as\s+)?(?:a\s+)?payee", d):
            if re.search(r"name", d):
                return "event.beneficiary.name", op or "eq", value
            if re.search(r"\bbank\b", d):
                return "event.beneficiary.bank", op or "eq", value
            return "event.beneficiary.account_id", op or "eq", value
        if re.search(r"where\s+the\s+remittance\s+came\s+from|remittance|source\s+country|country\s+(?:it|the\s+money)"
                     r"\s+came\s+from", d):
            return "event.source_country", op or "eq", value
        if re.search(r"who\s+paid\s+the\s+salary|salary\s+(?:source|payer)|source\s+of\s+the\s+salary|employer|"
                     r"paid\s+the\s+salary", d):
            return "event.source", op or "eq", value
        if re.search(r"device\s+before\s+the\s+change|old\s+device|previous\s+device|former\s+device", d):
            return "event.old_device_id", op or "eq", value
        if re.search(r"device\s+after\s+the\s+change|new\s+device", d):
            return "event.new_device_id", op or "eq", value
        if re.search(r"password\s+was\s+reset|reset\s+method|method", d):
            return "event.method", op or "eq", value
        if re.search(r"verdict\s+is\s+about|ref(?:erenced)?[\s_]seq|seq\s+of\s+the\s+earlier\s+event", d):
            return "event.ref_seq", op or "eq", value
        if re.search(r"\bverdict\b", d):
            if value is None or (isinstance(value, str) and value not in self.strings):
                if re.search(r"legit|genuine|not\s+fraud|honest", d):
                    return "event.verdict", "neq" if op == "neq" else "eq", "LEGIT"
                if re.search(r"fraud", d):
                    return "event.verdict", "neq" if op == "neq" else "eq", "FRAUD"
            return "event.verdict", op or "eq", value
        if re.search(r"\blogin\b|\blog\s+in\b", d) and re.search(r"worked|work|succe|fail", d):
            ok = not re.search(r"did\s+not|didn't|not\s+work|fail|unsuccess", d)
            return boolean("event.success", ok)
        if re.search(r"^(?:the\s+|this\s+)?customer's\s+(?:own\s+)?account$", d):
            return "event.account_id", op or "eq", value
        if re.search(r"payee|recipient|counterparty", d):
            if re.search(r"name", d):
                return "event.counterparty.name", op or "eq", value
            if re.search(r"\bbank\b", d):
                return "event.counterparty.bank", op or "eq", value
            if re.search(r"date|first", d):
                return "event.counterparty.first_seen", op or "eq", value
            return "event.counterparty.account_id", op or "eq", value
        if re.search(r"home\s+(?:city|district|area|town|geo)|usual\s+(?:city|district|place)", d):
            return "event.customer.home_geo", op or "eq", value
        if re.search(r"event\s+type|type\s+of\s+(?:the\s+|this\s+)?event|kind\s+of\s+event|\bit\s+is\s+an?\b|\bit's\s+an?\b|"
                     r"this\s+is\s+an?\b|event\s+is\s+an?\b", d):
            etype = self.type_value(d, value)
            if etype:
                return "event.type", op or "eq", etype
        if re.search(r"\bagent\b", d):
            return "event.agent_id", op or "eq", value
        if re.search(r"\bcard\b", d):
            return "event.card_id", op or "eq", value
        if re.search(r"\bdevice\b", d):
            return "event.device_id", op or "eq", value
        if re.search(r"\bgeo\b|made\s+(?:in|from|at)|location|\bcity\b|\bdistrict\b|\bplace\b|\bwhere\b|"
                     r"\bfrom\b", d) and strings:
            return "event.geo", op or "eq", value
        if re.search(r"customer(?:'s)?\s+(?:id|identifier)|customer\s+is\s+⟦", d) or \
                re.search(r"^(?:the\s+|this\s+)?customer$", d):
            vals = value if isinstance(value, list) else [value]
            vals = [v.upper().replace(" CUSTOMER", "").replace(" ", "_") if isinstance(v, str) and v not in self.strings
                    else v for v in vals]
            if vals and all(v in SEGMENTS for v in vals):
                if not isinstance(value, list):
                    return self.enum_fact("event.customer.segment", op, value, d)
                return "event.customer.segment", op or "eq", value
            if vals and all(v in AGE_BANDS for v in vals):
                return "event.customer.age_band", op or "eq", value
            return "event.customer.id", op or "eq", value
        if re.search(r"account\s+(?:id|identifier|number)|own\s+account|source\s+account", d):
            return "event.account_id", op or "eq", value
        if re.search(r"\bamount\b|\btaka\b|\bpayment\s+is\b|\bsum\b|\bvalue\b", d) or (
                op in ("gt", "gte", "lt", "lte") and isinstance(value, int)):
            return "event.amount", op or "eq", value
        return UNDEFINED, op or "eq", value

    def type_value(self, d, value):
        if isinstance(value, str) and value.isupper():
            return value
        if isinstance(value, list):
            return value
        for etype, pattern in TYPE_PATTERNS:
            if re.search(pattern, d):
                return etype
        return None

    def enum_fact(self, fact, op, value, d):
        def enum_of(word):
            if not isinstance(word, str):
                return word
            w = word.lower().strip()
            table = {
                "event.rail": [("npsb", "NPSB"), ("beftn", "BEFTN"), ("rtgs", "RTGS"),
                               ("internal|within the bank|inside the bank|this bank", "INTERNAL")],
                "event.customer.segment": [("student", "STUDENT"), ("salaried", "SALARIED"),
                                           ("business", "BUSINESS"), ("elderly|older", "ELDERLY"),
                                           ("expat", "EXPAT_FAMILY"), ("general", "GENERAL")],
                "event.entry_mode": [("online", "ONLINE"), (r"point of sale|\bpos\b|in person|shop|store", "POS")],
                "event.customer.age_band": [(r"60\s*\+|60 ormore|60 or (?:more|older)|over 60", "60+"),
                                            (r"18\D+25", "18-25"), (r"26\D+35", "26-35"),
                                            (r"36\D+45", "36-45"), (r"46\D+59", "46-59")],
            }[fact]
            for pattern, code in table:
                if re.search(pattern, w):
                    return code
            return word
        if isinstance(value, list):
            return fact, op, [enum_of(v) for v in value]
        if fact == "event.customer.age_band":
            band = enum_of(self.t)
            if band != self.t:
                return fact, "eq" if op in (None, "gte", "eq") else op, band
        if isinstance(value, str) and value in self.strings:
            return fact, op or "eq", value
        if isinstance(value, str):
            value = enum_of(value)
        code = enum_of(d if value is None or not isinstance(value, str) else value)
        if op is None and isinstance(code, str) and re.search(r"\b(?:is|are|was)\s+not\b|\bisn't\b|\bnot\s+an?\b", d):
            return fact, "neq", code
        if op in (None, "eq") and isinstance(code, str):
            return fact, "eq", code
        return fact, op or "eq", value if value is not None else code


SEGMENTS = {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"}
AGE_BANDS = {"18-25", "26-35", "36-45", "46-59", "60+"}


def _match_feature(want, keys):
    def attrs(f):
        return {"types": f.types, "window": f.window, "agg": f.agg, "filt": f.filt,
                "include": f.include_current, "field": f.field}

    names = list(FEATURES)
    checks = ["types", "agg", "window", "filt", "include", "field"]

    def pick(required):
        cands = []
        for name in names:
            a = attrs(FEATURES[name])
            ok = True
            for c in required:
                mine = want.get(c)
                if c == "field" and want["agg"] not in ("distinct", "last"):
                    continue
                if c == "include" and want["agg"] in ("mins_since", "last"):
                    continue
                if a[c] != mine:
                    ok = False
                    break
            if ok:
                cands.append(name)
        if len(cands) > 1 and keys:
            keyed = [n for n in cands if FEATURES[n].key in keys]
            if keyed:
                order = {k: i for i, k in enumerate(keys)}
                keyed.sort(key=lambda n: order[FEATURES[n].key])
                cands = keyed
        return cands

    cands = pick(checks)
    if not cands:  # same window, only "does the current event count" unsaid or differently said
        cands = pick([c for c in checks if c != "include"])
    if not cands and want["window"] is not None:
        # a window the table does not define is an undefined feature (reads as missing)
        loose = pick([c for c in checks if c != "window"])
        if loose:
            return UNDEFINED
    if not cands:
        relaxations = [["include"], ["filt"], ["include", "filt"]]
        if want["types"] != set(OUT):  # "outgoing payments" is always said in full: never relax it
            relaxations += [["types"], ["types", "include"]]
        for relax in relaxations:
            cands = pick([c for c in checks if c not in relax])
            if cands:
                break
    return cands[0] if cands else None


# ============================================================ entry point
def parse_rule(text):
    """Return {"when", "then": {"decision", "reason", "freeze"}, "stop"} or None."""
    prepared = Text(text)
    outcome = _outcome(prepared.s)
    if outcome is None:
        return None
    then, stop = outcome
    cond = Cond(_strip_outcome(prepared.s)).protect()
    tokens = _tokens(cond.t)
    if not tokens:
        when = {"all": []}
    else:
        when = Grammar(tokens, lambda leaf: Leaf(leaf, cond, prepared.strings).compile()).sequence()
    return {"when": when, "then": then, "stop": stop}
