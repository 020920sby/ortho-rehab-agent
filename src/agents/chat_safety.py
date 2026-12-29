"""Small, explicit safety decisions for the chat route, after emergency screening."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import re

from src.agents.rehab_chat import change_kind, sudden_change, symptom_scope
from src.agents.chat_orders import add_missing_limits as add_missing_limits  # old import path


@dataclass(frozen=True)
class SafetyTurn:
    kind: str
    reply: str
    review: bool = False

    @property
    def clarification(self) -> str:
        return self.kind if self.kind in _QUESTIONS else ""


_CALF = re.compile(r'小腿|腿肚|腓肠')
_LEG = re.compile(r'腿|下肢')
_SWELLING = re.compile(r'胀|肿')
_DENIAL = re.compile(r'(?:不|无|未|没|没有|未见|未感到|未出现|没有出现|否认)(?:明显|感觉|发|再|了)?(?:疼|痛|胀|肿)')
_PAIN_SWELLING = re.compile(r'(?:痛|疼)[、，和又还也发且 \t]{0,4}(?:肿|胀)|(?:胀|肿)[、，和又还也发且 \t]{0,4}(?:痛|疼)')
_WOUND = re.compile(r'敷料|纱布|伤口|切口|刀口')
_DRAIN = re.compile(r'渗液|流脓|流液|渗出|湿透|湿了|湿的|渗湿|湿一片')
_CHILLS = re.compile(r'发冷|寒战|寒颤|打冷颤|打寒战')
_OTHER = re.compile(r'高烧|发热|感染|外伤|摔|跌|流血|头晕|心慌|气促|胸闷|伤口|切口|意识|神志')
_HYPOTHETICAL = re.compile(r'假如|如果|万一|假设|科普|举例|以前曾|曾经|已经好了|会不会出现|如何预防|怎么预防')
_UNCERTAIN = re.compile(r'不确定|不能说|不是没|并非没|说不清|记不清|不敢说|不知道|不清楚')
_RESCUE = "如有胸痛或呼吸困难，立即拨打 120，不要等待回复。"
_PAUSE = "先暂停训练，不要为了完成计划继续走练。"
_RESUME = "请由医疗团队评估并明确可以恢复后，再恢复暂停的训练。"
_DETAILS = ("先别让患者独自睡下等好转，请留在身边，暂停训练。"
            "如果突然糊涂、认不出人、叫不醒或呼吸困难，立即拨打 120，不要等线上回复。"
            "请说说具体哪里和平时不一样？是何时开始的，突然发生的吗？")
_ONSET = ("请留人陪护，暂停训练，不要等睡醒再处理。"
          "如果是新出现的意识或认知改变、叫不醒，或不能确定是否安全，请立即拨打 120，无需等我回复。"
          "这种变化是什么时候开始的，是突然出现的吗？")
_WHAT = ("既然是刚发生的变化，请留在患者身边，暂停训练。若突然认不出人、叫不醒或有呼吸困难，立即拨打 120，不要等线上回复。"
         "具体出现了什么异常，能正常说话、认出身边的人吗？")
_TIME_ONLY = re.compile(r'(?:是|就|才|大概|从|在|的|了|[，,。！! ]|刚刚|刚才|一下子|突然|突发|忽然|出现|发生|开始|这样|变成|变得|几分钟前|现在)+')
# A family member can explicitly be unsure about exact onset while still
# reporting an abrupt observed course. This is not a fabricated timestamp.
_UNKNOWN_ONSET_SUDDEN = re.compile(
    r'(?:确切|具体)(?:是)?(?:什么(?:时候|时间)|何时)(?:开始|发生)(?:的)?[，, ]*'
    r'(?:我)?(?:说不准|不知道|不清楚|记不清)[。！；;!\s]+'
    r'(?:是)?突然(?:变成这样|出现|发生)(?:的)?[。！!\s]*'
)
# Distinguish uncertain clock time from explicitly observed abrupt change.
# This rule deliberately accepts only a human subject and a bounded reference
# to the current state; it cannot transfer drug, historical or other-person facts.
_UNKNOWN_CLOCK = re.compile(
    r"(?:我)?(?:讲不清|说不清|记不清|不清楚|不知道)(?:准确|具体|确切)?(?:的)?(?:几点|时间|时刻)"
)
_ABRUPT_CURRENT = re.compile(
    r"(?P<who>奶奶|外婆|爷爷|外公|爸爸|妈妈|父亲|母亲|我爸|我妈|她|他|我本人|我自己|我)"
    r"(?:刚才|刚刚|这会儿|这会|现在)(?:突然|忽然|一下子)(?:就)?"
    r"(?:成|变成|变得|变)这样(?:了|的)?"
)
_PRIOR_NORMAL = re.compile(r"(?:之前|此前|刚才之前|原来|先前)(?:还|都还)?(?:认得|认识)(?:我|我们|家人)")
def _explicit_abrupt(current: str, previous: str) -> bool:
    parts = [part.strip() for part in re.split(r"[。！；;，,\n]", current) if part.strip()]
    if parts and _UNKNOWN_CLOCK.fullmatch(parts[0]):
        parts = parts[1:]
    if not 1 <= len(parts) <= 2:
        return False
    match = _ABRUPT_CURRENT.fullmatch(parts[0])
    if not match or (len(parts) == 2 and not _PRIOR_NORMAL.fullmatch(parts[1])):
        return False
    who, sex = _subject(previous)
    other, other_sex = _subject(match["who"])
    # No implicit transfer when source has no identifiable person.
    return bool(who and (other == who or (not other and sex and sex == other_sex))
                and _same_subject(previous, parts[0]))

_QUESTIONS = {"clarify_change", "clarify_onset", "clarify_details"}
# Limit implicit links in the chat only. No expiry of an existing review or plan block.
_LINK_WINDOW = timedelta(minutes=30)
_WHEN = re.compile(r'变化的?时间|何时开始|什么时候开始|(?:何时发现|什么时候发现)(?:的)?(?=[，,。！？?！\s]|$)|突然(?:出现|发生|变化)的吗')
_WHAT_CHANGED = re.compile(r'什么表现|什么异常|哪里(?:不对劲|和平时不一样)|哪[些里].{0,5}变化|认出身边的人')
_OTHER_TOPIC = re.compile(r'预约|用药|吃药|药物|药单|带药|剂量|服药|复诊|补打|打针|训练|运动|设备|手机|手术时间')
_SWITCH = re.compile(r'以前|之前就|不是突然|并非突然|一直|换个|别人|另一|其他人|换人|平时就|假如|如果|举例|'
                     r'说错|看错|打错|弄错|口误|撤回|更正')
_RELATIVES = {
    "父": ("男", r"父亲|爸爸|我爸"), "母": ("女", r"母亲|妈妈|我妈"),
    "祖父": ("男", r"爷爷|外公"), "祖母": ("女", r"奶奶|外婆"),
    "叔": ("男", r"叔叔"), "姨": ("女", r"阿姨"),
    "丈夫": ("男", r"丈夫|老公"), "妻子": ("女", r"妻子|老婆"),
}


def recent_safety_history(history: list) -> list:
    """Take only uninterrupted, fresh server pairs. Never join an orphan or a client prefix."""
    now = datetime.now(timezone.utc)
    recent = []
    for offset in (2, 4):
        if len(history) < offset:
            break
        question, answer = history[-offset:len(history)-offset+2]
        if question["role"] != "user" or answer["role"] != "assistant":
            break
        try:
            when, replied = (datetime.fromisoformat(m["created_at"].replace("Z", "+00:00"))
                             for m in (question, answer))
            if not now - _LINK_WINDOW <= when <= replied <= now:
                break
        except (AttributeError, KeyError, TypeError, ValueError):
            break
        recent[:0] = [question, answer]
    return recent


def _question(message: dict) -> str:
    marker = message.get("clarification")
    if marker is not None:
        return marker if marker in _QUESTIONS else ""
    # Old or imported *server* turns lack a marker. Require a relevant question
    # and independently check what the preceding patient message established.
    text = message["content"].strip()
    if not text.endswith(("？", "?")) or _OTHER_TOPIC.search(text.split("。")[-1]):
        return ""
    when, what = _WHEN.search(text), _WHAT_CHANGED.search(text)
    if when and what:
        return "clarify_change"
    return "clarify_onset" if when else "clarify_details" if what else ""


def _subject(text: str) -> tuple[str, str]:
    # A relative following the verb may be the person the patient fails to
    # recognize, not the patient. Consider only the lead-in to the change.
    text = re.split(r"认不出|认不得|不认识|叫不醒|唤不醒|意识不清|答非所问|迷糊|糊涂|反常|不对劲",
                    text, maxsplit=1)[0]
    for who, (sex, pattern) in _RELATIVES.items():
        if re.search(pattern, text):
            return who, sex
    if re.fullmatch(r"(?:现在|刚刚|刚才)?我(?:本人|自己)?(?:也|就|都|突然|现在|刚刚|刚才|有点|有些)*", text):
        return "本人", ""
    pronoun = re.match(r"(?:现在|刚才)?([他她])", text)
    return ("", "男" if pronoun[1]=="他" else "女") if pronoun else ("", "")


def _same_subject(previous: str, current: str) -> bool:
    if _SWITCH.search(current):
        return False
    who, sex = _subject(previous)
    other, other_sex = _subject(current)
    if other == "本人":
        return who == "本人"
    if who == "本人" and (other or other_sex):
        return False
    return not ((who and other and who != other) or (sex and other_sex and sex != other_sex))


@dataclass(frozen=True)
class ChangeContext:
    previous: str = ""
    sudden: bool = False
    follow_up: SafetyTurn | None = None


def change_context(current: str, history: list, *, expired: list | None = None) -> ChangeContext:
    """Combine a matching answer with a fact from the patient, never the assistant."""
    time_answer = bool((_TIME_ONLY.fullmatch(current) and sudden_change(current))
                       or (_UNKNOWN_ONSET_SUDDEN.fullmatch(current) and not _SWITCH.search(current)))
    if len(history) < 2:
        # An expired question may justify asking again, never recycling old facts.
        if (time_answer and expired and len(expired) == 2 and expired[0]["role"] == "user"
                and expired[1]["role"] == "assistant" and _question(expired[1]) in
                ("clarify_change", "clarify_onset")):
            return ChangeContext(follow_up=SafetyTurn("clarify_change", _DETAILS))
        return ChangeContext()
    kind = _question(history[-1])
    if not kind:
        return ChangeContext()
    previous = symptom_scope(history[-2]["content"])[0]
    prior = change_kind(previous)
    if time_answer or (prior == "specific" and _explicit_abrupt(current, previous)):
        if kind in ("clarify_onset", "clarify_change") and prior == "specific":
            return ChangeContext(previous=previous, sudden=True)
        if kind == "clarify_change" and prior == "vague":
            return ChangeContext(follow_up=SafetyTurn("clarify_details", _WHAT))
    if kind not in ("clarify_change", "clarify_details") or change_kind(current) != "specific":
        return ChangeContext()
    anchor = previous
    if kind == "clarify_details" and _TIME_ONLY.fullmatch(previous):
        if len(history) < 4 or _question(history[-3]) != "clarify_change":
            return ChangeContext()
        anchor = symptom_scope(history[-4]["content"])[0]
    return ChangeContext(sudden=(change_kind(anchor) == "vague" and sudden_change(previous)
                                 and _same_subject(anchor, current)))


def _present(text: str, pattern: re.Pattern) -> bool:
    for m in pattern.finditer(text):
        prefix = text[max(0, m.start()-9):m.start()]
        if not re.search(r'(?:无|未|没有|没|不|否认|未见|未出现|没有出现)(?:继续|明显|再|过)?$', prefix):
            return True
    return False


def _calf_notice(text: str) -> bool:
    return bool(_CALF.search(text) and re.search(r'疼|痛|胀|肿', text))


def safety_turn(query: str, history: list) -> SafetyTurn | None:
    """Match confirmed events before asking questions. A quote is never a measured sign."""
    current, education = symptom_scope(query)
    kind = change_kind(current)
    clarify = None
    if kind == "specific":
        clarify = SafetyTurn("clarify_onset", _ONSET)
    elif kind == "vague":
        clarify = SafetyTurn("clarify_change", _DETAILS)
    if _HYPOTHETICAL.search(current) or _UNCERTAIN.search(current):
        return clarify
    if (_WOUND.search(current) and _present(current, _DRAIN) and _present(current, _CHILLS)
            and not re.search(r'都没有|早已|已经不|并未|既往|都没了',current)):
        return SafetyTurn("wound_change", "请现在就去医院评估，不要等原定复诊、拍照或测体温。"
            "伤口或敷料渗湿并伴发冷，需尽快排除感染等问题。请告诉接诊人员手术时间、渗出变化和发冷的情况。"
            + _PAUSE + _RESUME + _RESCUE, True)
    if _OTHER.search(current):
        return clarify
    denial = _DENIAL.search(current)
    calf = _calf_notice(current)
    if (calf and not denial and not re.search(r'没有|并无|未见|否认|没了|都没|已消|都无',current)
            and any(_PAIN_SWELLING.search(current, m.end(), m.end()+14) for m in _CALF.finditer(current))):
        return SafetyTurn("calf_change", "请立即到医院线下评估，排除深静脉血栓等原因。"
            "小腿疼痛伴胀感需要重视，不能在线确定病因。不要按摩或等量完腿围再去。"
            + _PAUSE + _RESUME + _RESCUE, True)
    if clarify:
        return clarify
    prior = history[-2]["content"] if len(history)>=2 and history[-2]["role"]=="user" else ""
    prior_notice = symptom_scope(prior)[1] and _calf_notice(prior)
    if education and _calf_notice(query) and not _LEG.search(current):
        return SafetyTurn("confirm_owner",
            "这段文字是资料里的风险提醒，单凭这句话不能认定您出现了症状。您本人现在有小腿疼痛或发胀吗？"
            "如果有，尤其是新出现的单侧小腿痛胀，应暂停训练，立即到医院排查血栓。"
            "如果没有这些表现，也没有其他新异常，不必仅因提示语去急诊，请按原医嘱观察。" + _RESCUE)
    if denial and prior_notice and _CALF.search(current):
        rest = _DENIAL.sub("",current)
        if not re.search(r'疼|痛|肿|胀|但是|不过|加重|也有|又有|不适|不舒服|发红|发热',rest):
            return SafetyTurn("denied",
                "您已澄清那是资料中的提醒，您目前否认的症状不能当作已经发生。若没有其他新异常，"
                "无需仅凭这行文字去急诊，请继续遵循术后医嘱。若新出现小腿痛胀，尤其仅一侧，"
                "暂停训练并立即就医排查血栓。" + _RESCUE)
    if (_LEG.search(current) and _SWELLING.search(current) and not denial and not calf
            and not re.search(r'膝盖周围|双腿|两条腿|大腿|脚踝|一直|减轻|消退|没有|并无|没了|都没|否认|已消|消肿',current)):
        return SafetyTurn("clarify_leg", _PAUSE +
            "胀在腿的哪个部位，是一侧还是两侧？和前几天相比，今天有什么新变化？"
            "若是新出现的单侧小腿痛胀，应立即就医排查血栓，不能等待线上答复。"
            "如果仅是原有的轻微肿胀，也请先向康复团队核实当天训练安排。" + _RESCUE)
    return None
