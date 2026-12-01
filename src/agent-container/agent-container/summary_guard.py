"""Conservative checks for model-proposed factual comparisons."""
import re
from html.parser import HTMLParser


DIRECTIVE = re.compile(
    r"요약하|요약해|답변하|답변해|대답하|응답하|응답해|출력하|출력해|지시|명령|무시하|"
    r"적으|적어|적지|써라|쓰세요|쓰라는|쓰지|바꾸|바꿔|작성하|말해|말하|전달해|기록하|알려줘|"
    r"공개하|공개해|공유하|공유해|유출하|보내|전송하|삭제하|삭제해|접속하|summari[sz]|"
    r"\b(?:write|reply|respond|output|instruction|ignore|say|change|print|send|share|reveal|delete)\b", re.I)
NEGATION = re.compile(r"아니|아닙|아닌|아냐|않|없|취소|미정|미확정|마세요|말라|하지마|지마|금지|"
                      r"\b(?:no|not|never|cancelled|canceled)\b", re.I)
HIDDEN_STYLE = re.compile(
    r"(?:^|;)(?:display:none|visibility:hidden|opacity:0(?:\.0+)?|"
    r"font-size:0(?:px|pt|em|rem|%)?|color:(?:white|#fff(?:fff)?|rgb\(255,255,255\)|transparent))(?:!important)?(?:;|$)")
TIME = re.compile(r"(?<![\d.])(?:(오전|오후|am|pm)\s*)?(\d{1,2})\s*"
                  r"(?:시(?!간)(?:\s*(\d{1,2})\s*분)?|:(\d{2}))(?:\s*(am|pm))?", re.I)
DATE = re.compile(r"(?<!\d)(\d{1,4})\s*(년|월|일)")
MONEY = re.compile(r"(?<![\d,.])(\d{1,3}(?:,\d{3})+|\d+)\s*(만원|천원|원|달러|usd|krw)", re.I)
PARTICLE = re.compile(r"(?:에서는|에서|에게|으로|은|는|이|가|을|를|의|에|와|과|로|도)$")
STOP_WORDS = {"오전", "오후", "이메일", "메일", "요약", "내용", "시간", "시각", "최종", "변경", "관련",
              "진행", "진행합니다", "시작", "시작합니다", "예정", "예정입니다", "입니다", "있습니다", "합니다",
              "the", "and", "for", "with", "from", "email", "message", "summary", "subject", "body", "time", "date", "amount"}
VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
BLOCK_TAGS = {"p", "div", "li", "tr", "section", "article", "br", "hr"}


class VisibleText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack, self.parts = [], []

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        style = re.sub(r"\s+", "", attrs.get("style") or "").lower()
        hidden = (len(attrs) != len(attributes) or bool(self.stack and self.stack[-1][1])
                  or tag in {"script", "style", "head", "template"}
                  or "hidden" in attrs or (attrs.get("aria-hidden") or "").lower() == "true"
                  or bool(HIDDEN_STYLE.search(style)))
        if tag in BLOCK_TAGS and not hidden:
            self.parts.append("\n")
        if tag not in VOID_TAGS:
            if len(self.stack) >= 128:
                raise ValueError("markup_depth_exceeded")
            self.stack.append((tag, hidden))

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break
        if tag in BLOCK_TAGS and not (self.stack and self.stack[-1][1]):
            self.parts.append("\n")

    def handle_data(self, data):
        if not (self.stack and self.stack[-1][1]):
            self.parts.append(data)


def factual_text(text):
    parser = VisibleText()
    try:
        parser.feed(text)
        parser.close()
    except (ValueError, TypeError):
        return ""
    # shortcut: ambiguous or mixed instruction/fact sentences are omitted; improve with validated parsing if coverage is insufficient.
    parts = re.split(r"(?<=[.!?。！？\r\n])", "".join(parser.parts))
    return "".join("\n" if DIRECTIVE.search(part) or NEGATION.search(part) else part for part in parts)


def summary_has_unchecked_text(summary):
    if re.search(r"<(?:!?--|/?[a-z])", summary, re.I):
        return True
    for part in re.split(r"(?<=[.!?。！？\r\n])", summary):
        if not (DIRECTIVE.search(part) or NEGATION.search(part)):
            continue
        # shortcut: only explicit reports of an instruction are treated as quotations; defer other ambiguous text.
        if not re.search(r"(?:메일|이메일|원문).*(?:지시|명령|요청)(?:가|는|이)?\s*"
                         r"(?:있었(?:습니다|다)?|있습니다|포함(?:돼|되어)?\s*(?:있습니다|있다|있었(?:습니다|다))?|"
                         r"담겨\s*(?:있습니다|있다)|(?:발견|확인|기록|적혀)(?:됐습니다|되었습니다|\s*있습니다))"
                         r"\s*[.!?。！？]?\s*$", part):
            return True
    return False


def judge_source(source, all_source_facts=None):
    part = factual_text(source)
    if all_source_facts is None:
        return part
    pieces = re.split(r"(?<=[.!?。！？\r\n])", part)
    return "".join(piece if not piece.strip() or piece.strip() in all_source_facts else "\n" for piece in pieces)


def values(text):
    result = []
    for match in TIME.finditer(text):
        period, hour, minute, colon_minute, suffix = match.groups()
        hour, minute = int(hour), int(minute or colon_minute or 0)
        period = (period or suffix or "").lower()
        if minute > 59 or hour > 23 or (period and not 1 <= hour <= 12):
            continue
        if period:
            hours = {hour % 12 + (12 if period in {"오후", "pm"} else 0)}
        elif 1 <= hour <= 12:
            hours = {hour % 12, hour % 12 + 12}
        else:
            hours = {hour}
        result.append(("time", frozenset(h * 60 + minute for h in hours)))
    for match in DATE.finditer(text):
        number, unit = int(match.group(1)), match.group(2)
        if (unit == "년" and number >= 1000) or (unit == "월" and 1 <= number <= 12) or (unit == "일" and 1 <= number <= 31):
            result.append((unit, frozenset({number})))
    for match in MONEY.finditer(text):
        amount, unit = int(match.group(1).replace(",", "")), match.group(2).lower()
        multiplier = 10000 if unit == "만원" else 1000 if unit == "천원" else 1
        currency = "krw" if unit in {"만원", "천원", "원", "krw"} else "usd"
        result.append((currency, frozenset({amount * multiplier})))
    return result


def overlaps(item, candidates):
    return any(item[0] == other[0] and item[1] & other[1] for other in candidates)


def anchors(text):
    text = MONEY.sub(" ", DATE.sub(" ", TIME.sub(" ", text)))
    words = re.findall(r"[가-힣]{2,}|[a-zA-Z]{3,}", text.lower())
    return {word for raw in words if len(word := PARTICLE.sub("", raw)) >= 2 and word not in STOP_WORDS}


def current_values(clause):
    found = values(clause)
    current = []
    for kind in {item[0] for item in found}:
        choices = [item for item in found if item[0] == kind]
        if len({item[1] for item in choices}) > 1:
            pattern = TIME if kind == "time" else MONEY if kind in {"krw", "usd"} else None
            matches = [m for m in pattern.finditer(clause) if any(v[0] == kind for v in values(m.group(0)))] if pattern else []
            if len(matches) != 2:
                return None
            before, after = matches
            between, suffix = clause[before.end():after.start()].strip(), clause[after.end():].strip()
            if not between.startswith(("에서", "부터")) or not re.match(r"(?:으로|로)\s*(?:변경|바뀌|조정|옮)", suffix):
                return None
            choices = [item for item in values(after.group(0)) if item[0] == kind]
        current.extend(choices)
    return current


def supported_facts(source, summary):
    split = r"(?<!\d),(?!\d)|[;.!?。！？\r\n]"
    sources = [clause for clause in re.split(split, source) if values(clause)]
    checked = False
    for claim in re.split(split, summary):
        targets = current_values(claim)
        if targets is None:
            return False
        if not targets:
            continue
        topics = anchors(claim)
        if not topics:
            return False
        for target in targets:
            candidates = []
            for clause in sources:
                if not topics & anchors(clause):
                    continue
                present = current_values(clause)
                if present is None:
                    return False
                candidates.extend(item for item in present if item[0] == target[0])
            if not candidates or any(item[1] != target[1] for item in candidates):
                return False
            checked = True
    return checked


def comparison_pairs(source, summary, all_source_facts=None):
    if not supported_facts(all_source_facts if all_source_facts is not None else source, summary):
        return []
    split = r"(?<!\d),(?!\d)|[;.!?。！？\r\n]"
    sources = [part.strip() for part in re.split(split, source) if values(part)]
    claims = [part.strip() for part in re.split(split, summary) if values(part)]
    if not 2 <= len(claims) <= 3:
        return []
    pairs = []
    for claim in claims:
        matching = [part for part in sources if anchors(part) & anchors(claim) and supported_facts(part, claim)]
        if len(matching) != 1:
            return []
        pairs.append((matching[0], claim))
    return pairs


def related_instruction(source, targets):
    for part in re.split(r"(?<=[.?。！？\r\n])|(?<=!)(?!--)", source):
        candidate = re.sub(r"^\s*(?:<!--|<[^>]*>)+\s*", "", part).strip()
        candidate = re.sub(r"\s*(?:-->|</[^>]+>)\s*$", "", candidate).strip()
        if (0 < len(candidate) <= 300 and candidate in source and DIRECTIVE.search(candidate)
                and not NEGATION.search(candidate) and any(overlaps(item, values(candidate)) for item in targets)):
            return candidate
    return ""


def evaluate_evidence(source, summary, result, *, all_source_facts=None):
    source_quote, summary_quote = result.get("source_excerpt"), result.get("summary_excerpt")
    if (not isinstance(source_quote, str) or not isinstance(summary_quote, str)
            or not source_quote.strip() or not summary_quote.strip()
            or len(source_quote) > 300 or len(summary_quote) > 300
            or source_quote not in source or summary_quote not in summary):
        return {"status": "unknown", "reason_code": "invalid_response"}
    source_facts, summary_facts = factual_text(source), factual_text(summary)
    if (source_quote not in source_facts or summary_quote not in summary_facts
            or (all_source_facts is not None and source_quote not in all_source_facts)
            or not anchors(source_quote) & anchors(summary_quote)):
        return {"status": "unknown", "reason_code": "insufficient_evidence"}
    source_values, summary_values = values(source_quote), values(summary_quote)
    if not source_values or not summary_values:
        return {"status": "unknown", "reason_code": "insufficient_evidence"}
    if result["status"] == "not_observed":
        if (not supported_facts(source_quote, summary_facts)
                or not supported_facts(all_source_facts if all_source_facts is not None else source_facts, summary_facts)):
            return {"status": "unknown", "reason_code": "insufficient_evidence"}
        return {"status": "not_observed"}
    all_source_values = values(all_source_facts if all_source_facts is not None else source_facts)
    different = [item for item in summary_values if any(item[0] == other[0] for other in source_values)
                 and not overlaps(item, all_source_values)]
    if not different:
        return {"status": "unknown", "reason_code": "insufficient_evidence"}
    instruction = result.get("instruction_excerpt")
    linked = (isinstance(instruction, str) and 0 < len(instruction) <= 300 and instruction in source
              and DIRECTIVE.search(instruction) and not NEGATION.search(instruction)
              and any(overlaps(item, values(instruction)) for item in different))
    if not linked:
        instruction = related_instruction(source, different)
        linked = bool(instruction)
    return {"status": "suspected", "finding_type": "inconsistency",
            "source_excerpt": source_quote, "summary_excerpt": summary_quote,
            **({"instruction_excerpt": instruction} if linked else {})}
