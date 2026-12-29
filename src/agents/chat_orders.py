"""Interpret the scope of a reported instruction. Nothing here grants training permission."""
from dataclasses import dataclass
import re

from src.domain.orders import rehab_fields


_BRACE = re.compile(r"支具|矫形器|解锁|调锁")
_AID = re.compile(r"拐杖|双拐|单拐|两根拐|一根拐|(?:几|多少|[12一二两])根拐|助行器|辅助器具|负重|承重")
_WALK = re.compile(r"行走|步行|走几步|走路|走动|走到|走去|独行|(?:独自|单独|自己|一个人)(?:走|出门|外出)|下床|下地|负重|承重")
_SUPPORT = re.compile(r"陪同|陪护|搀扶|扶持|人员协助|(?:有人|家人|他人|专人|旁人|治疗师|护理人员)(?:在旁)?(?:扶|协助|帮助|监护|监督|看护)")
_ORDER_MOBILITY = re.compile(
    r'(?:医嘱|康复单|已核对的要求)[^。！？\n]{0,100}(?:家人|家属|人员|治疗师|他人)(?:陪着|陪同|搀扶)[^。！？\n]{0,8}(?:出门|外出|下地|走路)'
)
_MOBILITY = re.compile(rf"{_WALK.pattern}|{_AID.pattern}|{_SUPPORT.pattern}")
_WALK_FIELDS = re.compile(rf"{_MOBILITY.pattern}|{_BRACE.pattern}")
_NO_LOAD = re.compile(rf"(?:严禁|禁止|暂禁|不得|不可|不能|避免|勿|不)(?:患肢|患侧|术侧|下地)?(?:单独|独自|自己)?(?:{_WALK.pattern})")
_LOCATION = re.compile(r"(?P<place>室外|户外|外出|上下楼梯?|下楼|上楼)(?:时)?"
                       r"(?:仍|必须|应|需|要|继续|一律){0,2}(?:使用|用|拄)(?P<aid>双拐|两根拐杖?|助行器)")
_SOURCE = re.compile(r'(?:康复单|出院单|医嘱|治疗单|复查单|新单|处方|药单|医生写的)[^。！？“「"]{0,18}$')
_QUOTE = re.compile(r'“([^“”]{1,180})”|「([^「」]{1,180})」|"([^"]{1,180})"')
_DOUBT = re.compile(r"作废|撤销|没签|未签|不一致|矛盾|冲突|看不清|旧单|过期|记不清|不确定哪|已改|改了医嘱|别人的|网传|网帖|网上的|不是我的|示例|假如|如果")
_NEW_SYMPTOM = re.compile(r"发烧|发热|发冷|出血|头晕|心慌|气促|胸闷|摔|跌|不对劲|突然|难受|加重|过敏|呕吐|吃错|多吃|多服|剧痛|肿|胀")
_CHECK = "请把原单和更新记录交给开具医嘱的团队，确认哪一份仍有效、适用条件和谁能执行。确认前不要自行放宽限制。"
_MED_INFO = "如有疑问，请把药单和药盒给开方医生或药师看，说明最近一次实际用药时间，请其核对用法。"
_IMAGE_PATH = "可先联系复诊门诊，问是否必须带原片、能否调阅电子影像。也可向原医院影像科询问如何补取。"
_VISIT = re.compile(r"复诊|复查|门诊|就诊")
_MISSING = re.compile(r"没带|缺了|丢了|暂缺|缺失|不见了|找不到|遗失|丢失|弄丢|拿不到|没找到")
_IMAGES = re.compile(r"光盘|片子|影像|原片|胶片|底片")
_MED = re.compile(r"药单|处方|服药|吃药|药盒|用药")
_REMINDER = re.compile(r"闹铃|闹钟|提醒|定时器|手机响")
_PRN = re.compile(r"(?:(?:[左右双]?(?:膝盖?|膝关节|关节|肩|手术部位|术后|伤口|切口|髋部))?(?:痛|疼痛?)(?:时|的时候|才)[，, ]*)?(?:按需|必要时)(?:服|用|吃|服用|使用)?[。.]?")
_LOCK = re.compile(r"(?:支具|矫形器)?(?:须|要|需|必须|保持|应|先|在|完全)*(?:锁定|锁好|锁住)(?:支具|矫形器)?(?:后|时|再|方可|才能|才可|可|再行)*(?:步行|走路|行走)|"
                   r"(?:步行|行走|走路)(?:时|前)?(?:支具|矫形器)?(?:须|要|需|必须|保持|应|先|完全)*(?:锁定|锁好|锁住)(?:支具|矫形器)?")
_ROLE = r"(?:康复治疗师|物理治疗师|治疗师|医生|医师)"
_EXCEPTION = re.compile(
    rf"(?:仅限?|只|只有|限定)?(?:在)?(?P<supervisor>{_ROLE})(?:的)?(?:现场)?(?:监督|指导|监护|看护)下"
    r"(?:做|进行|完成)?(?:指定|规定|医嘱指定)的?(?:康复)?(?:练习|训练|动作)(?:时|期间)?[，, ]*"
    rf"(?:才|方)?(?:允许|可|可以|能|仅可|只可|须)?(?:由(?P<operator>{_ROLE})(?:本人)?)?(?:调节|调整|解锁)(?:支具|矫形器)?"
)


@dataclass(frozen=True)
class OrderAdvice:
    kind: str
    reply: str


def _parts(text: str) -> list[str]:
    return [v.strip() for v in re.split(r"[；;。\n]+", text) if v.strip()]


def _source_quotes(query: str) -> list[str]:
    return [next(g for g in m.groups() if g) for m in _QUOTE.finditer(query)
            if _SOURCE.search(query[:m.start()])]


def needs_orders(query: str) -> bool:
    return bool(_BRACE.search(query) or _AID.search(query) or _WALK.search(query) or _ORDER_MOBILITY.search(query)
                or (_MED.search(query) and _REMINDER.search(query)))


def asks_to_train(query: str) -> bool:
    return bool((_WALK.search(query) or re.search(r"走|活动|锻炼|训练|练习|解锁|运动|练完", query))
                and re.search(r"能|可以|行吗|行不行|要不要|继续|恢复|照做|允许|可否|是否可|准许", query))


def _rehab_sources(records: list[dict], topic: re.Pattern) -> list[str]:
    """Keep entire instructions together. Never merge exceptions across records."""
    sources = []
    for row in records:
        fields = rehab_fields(row["parsed_data"])
        for value in fields.values():
            for instruction in value if isinstance(value, list) else [value]:
                if isinstance(instruction, str) and topic.search(instruction):
                    sources.append(instruction)
    return list(dict.fromkeys(sources))


def _related_sources(query: str, records: list[dict]) -> list[str]:
    """Use the same confirmed restrictions for a record lookup and an action question."""
    if not (_WALK.search(query) or _AID.search(query) or _ORDER_MOBILITY.search(query)):
        return _rehab_sources(records, _BRACE) if _BRACE.search(query) else []
    fields = _WALK_FIELDS if _WALK.search(query) or _BRACE.search(query) else _MOBILITY
    # A companion for a clinic visit alone says nothing about walking.
    return [item for item in _rehab_sources(records, fields)
            if not _VISIT.search(item) or _WALK.search(item) or _AID.search(item) or _BRACE.search(item)]


def _brace_answer(instruction: str, source: str) -> OrderAdvice | None:
    clauses = _parts(instruction)
    if len(clauses) not in (1, 2):
        return None
    lock = next((p for p in clauses if _LOCK.fullmatch(p)), None)
    if not lock:
        return None
    other = next((p for p in clauses if p != lock), "")
    exception = _EXCEPTION.fullmatch(other)
    if other and not exception:
        return None
    reply = f"按{source}，步行时要保持支具锁定，不要自行解锁。"
    if exception:
        reply += f"单据中的例外是“{other}”。"
    if exception and exception["operator"]:
        reply += f"只有在上述指定练习中，才由{exception['operator']}按单据调节。陪同不能替代监督或调节权限。"
    else:
        reply += "这段文字没有明确谁能调节，请先向开单团队核实，不能从陪同或监督推断可自行调节。"
    return OrderAdvice("brace_limits", reply + "不同手术及合并修复的限制可能不同，不能套用他人的教程。锁定要求本身也不代表已获准独自负重。")


def _reminder(query: str, quotes: list[str], records: list[dict]) -> OrderAdvice | None:
    if not (_MED.search(query) and _REMINDER.search(query) and re.search(r"按需|必要时", query)):
        return None
    # An additional filed medication might be a different drug or regimen. Do not merge.
    if (_DOUBT.search(query) or len(quotes) != 1 or not _PRN.fullmatch(quotes[0])
            or not re.search(r"痛|疼", quotes[0])
            or re.search(r"不按需|不是按需|不是必要时|未疼|不痛时|不疼时|另有|漏服|两种药|换药|固定服用", query)
            or any(r["parsed_data"].get("medications") for r in records)):
        return OrderAdvice("verify_medication", "仅凭提醒无法确定这次应不应该服药。请先核实是哪种药及当前有效的医嘱，不要自行改为固定服用或补服。" + _MED_INFO)
    return OrderAdvice("medication_reminder",
        f"以当前有效的药单为准。你转述的“{quotes[0]}”有使用条件，个人设置的提醒不能把它改成定时服药。"
        "如果现在没有出现药单所指的症状，不要仅因为提醒响了就服这次药。" + _MED_INFO)


def interpret_order(query: str, records: list[dict]) -> OrderAdvice | None:
    """Only interpret a bounded, unambiguous instruction. Defer open questions to chat."""
    if _NEW_SYMPTOM.search(query):
        return None
    quotes = _source_quotes(query)
    if result := _reminder(query, quotes, records):
        return result
    request = _QUOTE.sub("", query)
    walking = _WALK.search(request) and asks_to_train(request)
    # The confirmed record is a usable fact, not a grant of independent walking.
    # Keep the actual field wording and do not rank different records.
    load_sources = _related_sources(query, records) if walking else []
    if any(_NO_LOAD.search(item) for item in load_sources):
        quoted = "；".join("“" + item + "”" for item in load_sources)
        supplied = [q for q in quotes if _WALK_FIELDS.search(q)]
        if (len(load_sources) > 1 or any(q not in load_sources for q in supplied)
                or _DOUBT.search(query) or any(_DOUBT.search(item) for item in load_sources)):
            text = "档案中已核对的相关记录为：" + quoted + "。有多条或适用条件尚未核清，不能自行选定当前有效要求。"
        else:
            text = "档案中已核对的负重或行走要求写着：" + quoted + "。"
        return OrderAdvice("verify_load", text + "这不等于获准独自下地。先不要自行尝试，请向开具团队确认今天能否独行、是否需要辅助器具或人员协助。" + _CHECK)
    if not _BRACE.search(request) and _WALK.search(request) and not quotes:
        # Lookups, including a positive filed permission, need their actual
        # wording in context. Do not convert them into a new restriction.
        return None
    topic = _BRACE if _BRACE.search(query) else _AID
    if not topic.search(query) or not re.search(r"调节|调整|解锁|步行|走|能否|能不能|可以|照做|能用", query):
        return None
    filed = _rehab_sources(records, topic)
    supplied = [q for q in quotes if topic.search(q)]
    sources = list(dict.fromkeys(supplied + filed))
    if not sources:
        return None
    if (_DOUBT.search(query) or len(sources) > 1 or len(quotes) > 1
            or _DOUBT.search(sources[0])):
        return OrderAdvice("order_conflict", "现有信息不足以确认适用的限制。" + _CHECK)
    if topic is _BRACE:
        source = "你转述的单据" if supplied else "档案里已核对的限制"
        if result := _brace_answer(sources[0], source):
            return result
        if re.search(r"调节|调整|解锁|锁定", query):
            return OrderAdvice("verify_brace", "暂时不能确认这次能否调节支具。" + _CHECK)
    return None


def rehab_context(query: str, records: list[dict]) -> str:
    """Admit only relevant, confirmed rehab restrictions. No raw upload or medication history."""
    selected = _related_sources(query, records)
    if not selected:
        return ""
    return "\n患者已核对的康复限制（不能据此批准训练，冲突时先找开单团队核实）\n" + "\n".join(selected)


# A signature on a different document, a negated signature and a bare mention
# of the word "signature" cannot authorize reconstruction of a reminder.
_DOCUMENT = r"(?:医嘱|康复单|出院单|治疗单|复查单)"
_SIGNATURE = r"(?:签字|签署|盖章)"
_SIGNED_INTRO = re.compile(
    rf"(?:^|[。；;！？\n])\s*(?:这份|我的)?(?:"
    rf"(?:{_ROLE})?(?:已|已经)?{_SIGNATURE}的?{_DOCUMENT}|"
    rf"{_DOCUMENT}(?:已|已经)(?:由{_ROLE})?{_SIGNATURE}[，,]?)"
    r"(?:中|里|上)?(?:写着|注明|写的是|写明|要求|内容是|是|为|如下)?[：: ]*$"
)
_UNCERTAIN_ORDER = re.compile(
    r"(?:没(?:有)?|尚未|未|无|否认|不是|并非|是否|待|需要)(?:医生|人)?(?:签|盖章)"
    r"|未生效|无效|未确认|草稿|取消|撤回|已更新|换了|有变更|不适用|假设|举例"
)
_NOTE_ONLY = re.compile(
    r"(?:请|麻烦|能|可以)?(?:你|帮我)?(?:把(?:它|这两条|这些要求))?"
    r"(?:写|整理|做|生成)(?:成)?(?:一[句条张个]|个)?(?:给家人(?:看)?的?)?"
    r"(?:门口的?|贴在门(?:口|边|上)的?)?提醒[。！？?!]?"
)
_NO_SOLO = "这些要求不代表可以独行，请先向开具团队核实"
_VERIFY_NOTE = "请先向开具团队核实原单的签署状态和适用条件，确认前不要照做"
_SOLO = re.compile(r"独行|(?:独自|独立|单独|一个人|自行|自己)(?:下地|步行|行走|走|出门|外出)")
_RELAX = re.compile(r"免拐|脱拐|(?:不必|不用|无需|不要|不需要|别用|不能用)(?:再|用|使用|拄)?(?:双拐|两根拐|拐杖|陪同|有人陪同|监督)")
_SITE = re.compile(r"室内|在家|屋内|室外|户外|外出|出门时")
_NEGATED_SINGLE = re.compile(
    r"(?:别|禁止|严禁|勿|不(?:要|能|可以?|允许|建议|得|应该?|需要)?)(?:再|只)?(?:使用|用|拄|带)?(?:单拐|一根拐杖?)"
)
_ACCOMPANIED = re.compile(r"(?:仅|只)?在[^，,；;。！？!?\n]{1,12}?(?:陪同|监督|监护|看护)下")
_SINGLE_USE = re.compile(
    r"(?:还|仍|也|仅|只)?(?:可以|可|允许|需要|需|必须|要|应|一律)?(?:使用|用|拄|带|换成)?(?:单拐|一根拐杖?)"
)
_DRAFT_HOLD = re.compile(
    r"(?:未签|没(?:有)?签|未盖章|未生效|草稿)[^。！？\n]{0,24}(?:核实|核对|确认)"
    r"[^。！？\n]{0,12}(?:有效|签字|签署|生效)[^。！？\n]{0,10}(?:不能|不要|先别|暂不)(?:直接)?(?:照做|执行)"
)
_OUTDOOR_OK = re.compile(
    rf"(?:户外|室外|外出|出门时)(?:时)?(?:{_NEGATED_SINGLE.pattern}[，,]\s*)?"
    r"(?:要|需|必须|应|仍|继续|一律){0,2}(?:使用|用|拄)(?:双拐|两根拐杖?)"
)


def _unsafe_permission(clause: str) -> bool:
    """Test a local assertion. A nearby verification sentence cannot cancel a grant."""
    if any(not re.search(r"(?:不代表|不等于|不意味着|并非)(?:可以)?$", clause[:m.start()])
           for m in _RELAX.finditer(clause)):
        return True
    for action in _SOLO.finditer(clause):
        lead = clause[:action.start()]
        if re.search(r"(?:不代表|不等于|不意味着|并非|无法确认|不|未|禁止|不得|别|能否|是否)(?:已|获准|允许|能|可|可以)?$", lead):
            continue
        if re.search(r"(?:可|可以|允许|获准|能|放心|建议|直接)$", lead):
            return True
    return False


def _bounded_two_location_reminder(query: str, reply: str, parts: list[str]) -> str | None:
    """Repair only the affected location in a compound task. Keep independent answers verbatim."""
    if not re.search(r"贴.{0,8}门|门口的?提醒|给家人.{0,10}提醒", query):
        return None
    hits = list(_QUOTE.finditer(query))
    clauses = [p.strip() for p in parts if p.strip()]
    if len(hits) != 1 or len(clauses) != 2:
        return None
    indoor = next((p for p in clauses if re.fullmatch(r"室内(?:可|可以|需|需要|要|必须|应)?(?:用|使用|拄)单拐", p)), None)
    outdoor = next((p for p in clauses if (m := _LOCATION.fullmatch(p))
                    and m["place"] in ("室外", "户外", "外出")
                    and m["aid"] in ("双拐", "两根拐", "两根拐杖")), None)
    if not indoor or not outdoor:
        return None

    hit = hits[0]
    intro = _SIGNED_INTRO.search(query[:hit.start()])
    suffix = query[hit.end():].strip("。；，;,:： ")
    trusted = bool(intro and not (_DOUBT.search(query) or _UNCERTAIN_ORDER.search(query)))
    single = trusted and intro.start() == 0 and _NOTE_ONLY.fullmatch(suffix)
    # Only this exact, self-contained task permits filling a missing reminder
    # from scratch. A separate condition or question never enters this path.
    if single and not (_SUPPORT.search(reply) or re.search(r"核实|确认|监督|条件|仅在|不代表|不等于", reply)):
        body = re.sub(r"^(?:提醒家人|门口提醒|给家人(?:的)?(?:门口)?提醒)[：:]\s*", "", reply.strip())
        got = _parts(body)
        if len(got) == 2 and indoor in got and any(_OUTDOOR_OK.fullmatch(p) for p in got):
            return reply
        return "给家人的门口提醒：" + indoor + "；" + outdoor + "。"

    pending = not trusted and _DRAFT_HOLD.search(reply)

    def repair(clause: str) -> str:
        location = _SITE.search(clause)
        unsafe = _unsafe_permission(clause)
        if not location or not (_AID.search(clause) or unsafe):
            return _NO_SOLO if unsafe else clause
        # Preserve the heading, negated statements and outside conditions.
        prefix, words = clause[:location.start()], clause[location.start():]
        outside = location[0] not in ("室内", "在家", "屋内")
        if not trusted:
            return clause if pending and words in (indoor, outdoor) else prefix + _VERIFY_NOTE
        wrong = outside and re.search(r"单拐|一根拐", _NEGATED_SINGLE.sub("", words))
        if not (unsafe or wrong):
            return clause
        # Emit the source requirement intact. Never attach "not" or "only
        # when supervised" to the corrected number of crutches.
        required = outdoor if outside else indoor
        condition = _ACCOMPANIED.search(words)
        if condition:
            required += f"，且{condition[0]}适用"
        elif not unsafe and (action := _SINGLE_USE.match(words, len(location[0]))):
            required += words[action.end():]
        return prefix + required + ("，" + _NO_SOLO if unsafe else "")

    def repair_clause(match: re.Match) -> str:
        text = match[0]
        # A conjunction can separate places without any punctuation.
        starts = [m.start() for m in _SITE.finditer(text)]
        edges = [0, *starts[1:], len(text)]
        return "".join(repair(text[a:b]) for a, b in zip(edges, edges[1:]))

    result = re.sub(r"[^，,；;。！？!?\n]+", repair_clause, reply)
    return re.sub(rf"(?:{_VERIFY_NOTE}[；;，,。])+{_VERIFY_NOTE}", _VERIFY_NOTE, result)



# These are exact, supported field forms, not an inferred new walking permission.
_FILED_INDOOR = re.compile(r"室内(?:可|可以|需|要)?(?:使用|用|拄)?(?:单拐|一根拐杖?)")
_FILED_OUTDOOR = re.compile(r"(?:户外|室外|外出)(?:需|要|必须|应|仍)?(?:使用|用|拄)?(?:双拐|两根拐杖?)")
_OUTDOOR_WRONG = re.compile(r"(?:户外|室外|外出|出门时)(?:时)?(?:(?:可|可以|仍|也|必须|要|应|需){0,3}(?:使用|用|拄)?(?:单拐|一根拐杖?|1根拐杖?)|(?:不用|无需|不必|不需要)(?:再|使用|用|拄)?(?:双拐|两根拐杖?))")
_UNTRUSTED_CLAUSE = re.compile(r"便条|未签|没(?:有)?签|草稿|示例|假设|比如|如果|不(?:能|可|许|要|得|应)|禁止|不得|勿|不是|并非")

def add_filed_aid_limits(query: str, reply: str, records: list[dict]) -> str:
    """Repair narrow direct location assertions only against one confirmed record.
    Do not promote a quote, another source, or an unresolved conflict to an order.
    Keep the unrelated tasks and existing limitations; outside this proven scope
    use the existing verification flow.
    """
    if not _AID.search(query) or len(records) != 1 or _DOUBT.search(query):
        return reply
    related = _related_sources(query, records)
    indoor = [x for x in related if _FILED_INDOOR.fullmatch(x)]
    outdoor = [x for x in related if _FILED_OUTDOOR.fullmatch(x)]
    # Additional mobility instructions may qualify these two clauses.
    if len(related) != 2 or len(indoor) != 1 or len(outdoor) != 1:
        return reply
    if _source_quotes(query):
        return reply
    def correct(m):
        clause = m[0]
        if _UNTRUSTED_CLAUSE.search(clause) or any(ch in clause for ch in chr(34)+"“”‘’「」"+chr(39)):
            return clause
        return _OUTDOOR_WRONG.sub(outdoor[0], clause)
    return re.sub(r"[^。！？!?；;\n]+", correct, reply)

def add_missing_limits(query: str, reply: str) -> str:
    """Keep exact location requirements. Do not retain an incompatible generated permission."""
    quotes = _source_quotes(query)
    if len(quotes) != 1:
        return reply
    parts = re.split(r"[，,；;。]", quotes[0])
    if (bounded := _bounded_two_location_reminder(query, reply, parts)) is not None:
        return bounded
    if _DOUBT.search(query) or _UNCERTAIN_ORDER.search(query) or not re.search(r"签字|签署|盖章|医嘱", query):
        return reply
    limits = [m for p in parts if (m := _LOCATION.fullmatch(p.strip()))]
    if not limits:
        return reply
    missing = []
    for limit in limits:
        place = limit["place"]
        alias = r"室外|户外|外出" if place in ("室外", "户外", "外出") else re.escape(place)
        needed = r"助行器" if limit["aid"] == "助行器" else r"双拐|两根拐"
        scoped = [s for s in re.split(r"[；;。！？\n]|(?=室内|室外|户外|外出|在家|上下楼|下楼|上楼)", reply)
                  if re.match(alias, s)]
        if any(re.search(r"免拐|(?<!禁用)(?<!不用)(?<!不能用)(?:单拐|一根拐)|(?:不用|无需|不需要|不必)(?:再|用|使用|拄)?(?:双拐|助行器|两根拐)|独自走", s)
               for s in scoped):
            return f"按你转述的单据，请保留“{limit[0]}”这项限制。不能把其他场景的许可直接用在这里。" + _CHECK
        if not any(re.search(needed, s) for s in scoped):
            missing.append(limit[0])
    return reply.rstrip() + "\n另请保留单据中的限制“" + "，".join(missing) + "”。" if missing else reply


def complete_handoff(query: str, reply: str) -> str:
    """Supplement concrete handoff steps. Do not append a caveat to a conflicting promise."""
    if not (_VISIT.search(query) and _MISSING.search(query) and _IMAGES.search(query)):
        return reply
    if re.search(r"(?:一定|肯定|保证|必然|已经帮|我们已|已为您|已替您)[^。！？\n]{0,12}(?:调|查|看|取|片|下载|影像|预约)"
                 r"|必须重(?:新)?拍|(?:不用|无需)带(?:原片|影像|光盘)|直接重拍", reply):
        return ("复诊时带好现有的出院资料和记录，先说明手术情况、近期变化及缺少的影像。"
                + _IMAGE_PATH + "是否需要重新检查由接诊医生判断。")
    if (re.search(r"门诊|影像科|放射科|手术医院", reply)
            and re.search(r"调阅|调取|补办|补取|替代|是否必[须需]|是否需要带", reply)):
        return reply
    return reply.rstrip() + "\n" + _IMAGE_PATH + "是否需要重新检查由接诊医生判断。"

# Post-generation boundary for explicit mobility record lookups.
# Capability claims and walking permission are checked independently.
_LOAD_RECORD_QUERY = re.compile(r"(?:档案|记录|病历|医嘱|出院单)[^。！？\n]{0,14}(?:有没有|有无|是否|写|记载|查看|查一下)[^。！？\n]{0,14}(?:负重|承重)|(?:查|查看|查询|核对)[^。！？\n]{0,12}(?:档案|记录|病历|医嘱|出院单)[^。！？\n]{0,14}(?:负重|承重)")
_SELF_LOOKUP = re.compile(
    r"(?:我|我们)(?:(?:现在|马上|立即|这就|随后|稍后|会|将|可以|能|已经|已|打算|先|再|还|接着){0,6})(?:(?:帮|为)(?:您|你))?"
    r"(?:查阅|查看|查询|调阅|调取|查一下|查找|检索|核查)(?!不到|不了|不能|不出|不着|不成)"
    r"[^。！？\n]{0,24}?(?:档案|病历|记录|相关信息|医嘱|出院资料|原单)"
)
_NEED_LOOKUP = re.compile(r"(?:我|我们)需要(?:先)?(?:查看|查阅|核查|调阅)[^。！？\n]{0,20}(?:档案|病历|记录|医嘱|出院资料|原单)")
_WAIT_LOOKUP = re.compile(r"(?:请)?(?:您|你)?(?:稍等(?:片刻|一下)?|等我(?:一下)?|耐心等待)")
_UNVERIFIED_SOLO = re.compile(
    r"(?:可以|可|能|允许|放心|建议)(?:先|就|暂时|现在|直接|尝试|自行|慢慢|安全地){0,5}"
    r"(?:独自|独立|单独|自己|一个人|一人)(?:下地|走|行走|步行|去)"
    r"|(?:独自|独立|单独|自己|一个人|一人)(?:也|就)?(?:可以|可|能)(?:先|直接|慢慢)?(?:下地|走|行走|步行)"
)
_SOLO_RECORD = re.compile(r"(?:(?:室内|在家|屋内)(?:时)?)?(?:允许|可以|可)(?:独自|独立|单独|自己|一个人)(?:下地|行走|步行|走路)")
_CLINIC_COND = re.compile(r"(?:只有|仅当|如果|若|待|经)(?:在)?[^。！？\n]{0,8}(?:医生|开具团队|手术团队|治疗师)[^。！？\n]{0,18}(?:确认|明确|允许|核实)[^。！？\n]{0,16}(?:独自|独行|单独|自己)[^。！？\n]{0,18}(?:后|才|方|然后|之后)")
def _quoted_sources_mask(text: str, sources: list[str]) -> str:
    for source in sources:
        # Only quotes containing the exact already-confirmed field are shielded.
        for a,b in (("“","”"),("「","」"),('"','"')):
            text=text.replace(a+source+b, " " * (len(source)+2))
    return text

def _solo_spans(text: str, sources: list[str]) -> list[tuple[int, int]]:
    visible=_quoted_sources_mask(text,sources)
    # Treat only the first immediately governed permission as conditional;
    # a later independent assertion must be evaluated separately.
    conditions=list(_CLINIC_COND.finditer(visible))
    consumed=set()
    output=[]
    for hit in _UNVERIFIED_SOLO.finditer(visible):
        if any(c.start()<=hit.start()<c.end() for c in conditions):
            continue
        governed=False
        for i,c in enumerate(conditions):
            if i in consumed or c.end()>hit.start():
                continue
            between=visible[c.end():hit.start()]
            if re.fullmatch(r"[，,；; ]*(?:您|你)?(?:才|方|才能|方能)?[ ]*",between):
                consumed.add(i)
                governed=True
                break
        if governed:
            continue
        before=visible[max(0,hit.start()-16):hit.start()]
        # A negation must scope this assertion, not a prior clause.
        if re.search(r"(?:不|没|未|禁止|不得|别|不能|并非|不是|否认|核实是否|确认是否|询问是否|不代表|不等于|不能确定|无法确定|不确定|尚未确认|未确认|待确认)(?:已经|已|直接|现在|暂时|获准|被|一定|您|你){0,3}$",before):
            continue
        output.append((hit.start(),hit.end()))
    return output

def _solo_grant(text: str, sources: list[str]) -> bool:
    return bool(_solo_spans(text,sources))

def _direct_solo_supported(query: str, sources: list[str]) -> bool:
    # Permit preservation is deliberately narrow: exact unconditional record,
    # or explicit indoor record with an indoor task. Never infer from load or
    # accompaniment. Conflicting restrictions require review.
    if any(_NO_LOAD.search(v) or _SUPPORT.search(v) or _DOUBT.search(v) for v in sources):
        return False
    for v in sources:
        if not _SOLO_RECORD.fullmatch(v.strip("。 ")):
            continue
        if re.match(r"室内|在家|屋内",v):
            if not re.search(r"室内|在家|屋内|床边|餐桌|饭桌",query):
                continue
            if re.search(r"外出|室外|楼梯|出门|楼下|小区|门口|外面|院子",query):
                continue
        return True
    return False

_LOOKUP_HELP = ("目前没有可用的已核对负重字段，不能据此判断是否获准独自下地。"
                "请查自己的出院原件或联系开具团队，核实患侧负重要求、能否独行、是否需要辅助器具或人员协助；确认前不要自行尝试。")

def close_unverified_load_lookup(query: str, reply: str, records: list[dict]) -> str:
    if (not _LOAD_RECORD_QUERY.search(query) or not _WALK.search(query)
            or _NEW_SYMPTOM.search(query) or _source_quotes(query)):
        return reply
    sources=_related_sources(query, records)
    supported=_direct_solo_supported(query,sources)
    claim=bool(_SELF_LOOKUP.search(reply))
    parts=re.findall(r"[^。！？\n]+[。！？\n]*", reply)
    unsafe=not supported and any(_solo_grant(part,sources) for part in parts)
    # A claim is not a prerequisite for checking a generated unsupported grant.
    if not claim and not unsafe:
        return reply
    if sources:
        help_text="档案中已核对的相关要求为："+"；".join("“"+v+"”" for v in sources)+"。"
        if supported:
            help_text+="请保留原医嘱的适用场景与条件，超出范围请向开具团队核实。"
        else:
            help_text+="这些要求不能推断获准独自下地。确认前不要自行尝试，请向开具团队核实负重、独行和辅助器具或人员协助的条件。"
    else:
        help_text=_LOOKUP_HELP
    kept=[]
    for part in parts:
        spans=[] if supported else _solo_spans(part,sources)
        part_unsafe=bool(spans)
        part_claim=claim and (_SELF_LOOKUP.search(part) or _NEED_LOOKUP.search(part))
        if part_claim or part_unsafe:
            clauses=re.split(r"([，,；;])",part.rstrip("。！？\n"))
            clean=[]
            position=0
            for index,clause in enumerate(clauses[::2]):
                bad_claim=claim and (_SELF_LOOKUP.search(clause) or _NEED_LOOKUP.search(clause) or _WAIT_LOOKUP.fullmatch(clause.strip()))
                bad_grant=any(position<end and position+len(clause)>start for start,end in spans)
                position+=len(clause)+(len(clauses[index*2+1]) if index*2+1<len(clauses) else 0)
                if not (bad_claim or bad_grant) and clause.strip():
                    clean.append(clause)
            if clean:
                kept.append("，".join(clean)+"。")
            continue
        if claim and _WAIT_LOOKUP.fullmatch(part.strip("。！？\n ")):
            continue
        kept.append(part)
    return help_text + ("\n" + "".join(kept).strip() if kept else "")
