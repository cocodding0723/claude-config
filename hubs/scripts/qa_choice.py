#!/usr/bin/env python3
"""감독님 선택 카드: 질문·배경 embed + 선택지 버튼(5개 넘으면 셀렉트 메뉴) + '직접 답하기'.

custom_id 는 'qachoice:<번호>' · 'qachoice:sel' · 'qachoice:free' 로 상태를 담지 않음. 라벨은 누른 카드의 컴포넌트에서 읽어
봇이 재시작돼도 예전 카드 버튼이 그대로 동작함. 감독님(DIRECTOR_ID) 외 사람이 누르면 본인에게만 안내.
"""
PREFIX = "qachoice:"
BUTTONS_MAX = 5
FREE_LABEL = "직접 답하기"
COLOR, DONE_COLOR = 0x5865F2, 0x57F287
UPDATE, EPHEMERAL_REPLY, EPHEMERAL = 7, 4, 64


def card(question: str, context: str, choices: list, recommend: int = 0) -> dict:
    """메시지 본문(content 제외). recommend 는 1부터, 0 이면 없음"""
    labels = [f"{c} (추천)" if i + 1 == recommend else c for i, c in enumerate(choices)]
    embed = {"title": question[:256], "color": COLOR}
    if context:
        embed["description"] = context[:2000]
    free = {"type": 2, "style": 2, "label": FREE_LABEL, "custom_id": PREFIX + "free"}
    if len(labels) <= BUTTONS_MAX - 1:
        row = [{"type": 2, "style": 1 if i + 1 == recommend else 2, "label": lb[:80], "custom_id": f"{PREFIX}{i}"}
               for i, lb in enumerate(labels)]
        rows = [{"type": 1, "components": row + [free]}]
    else:
        sel = {"type": 3, "custom_id": PREFIX + "sel", "placeholder": "선택", "options":
               [{"label": lb[:100], "value": str(i), "default": False} for i, lb in enumerate(labels[:25])]}
        rows = [{"type": 1, "components": [sel]}, {"type": 1, "components": [free]}]
    return {"embeds": [embed], "components": rows}


def is_choice(it: dict) -> bool:
    return it.get("type") == 3 and str((it.get("data") or {}).get("custom_id", "")).startswith(PREFIX)


def picked_label(it: dict) -> str:
    """누른 버튼·고른 항목의 라벨. '직접 답하기'면 빈 문자열"""
    data, msg = it.get("data") or {}, it.get("message") or {}
    cid = data.get("custom_id", "")
    for row in msg.get("components") or []:
        for c in row.get("components") or []:
            if cid == PREFIX + "sel" and c.get("custom_id") == cid:
                want = (data.get("values") or [""])[0]
                return next((o["label"] for o in c.get("options") or [] if o.get("value") == want), want)
            if c.get("custom_id") == cid and cid != PREFIX + "free":
                return c.get("label", "")
    return ""


def handle(it: dict, director: str, relay) -> dict:
    """상호작용 응답 본문. relay(질문, 선택 라벨, 누른 사람, 링크) 는 선택이 확정될 때만 부름"""
    user = (it.get("member") or {}).get("user") or it.get("user") or {}
    if str(user.get("id", "")) != director:
        return {"type": EPHEMERAL_REPLY, "data": {"content": "감독님만 고를 수 있는 카드입니다.", "flags": EPHEMERAL}}
    if (it.get("data") or {}).get("custom_id") == PREFIX + "free":
        return {"type": EPHEMERAL_REPLY, "data": {"content": "이 스레드에 답글로 써 주세요. 담당에게 그대로 전달됩니다.", "flags": EPHEMERAL}}
    msg = it.get("message") or {}
    label = picked_label(it)
    embed = dict((msg.get("embeds") or [{}])[0], color=DONE_COLOR, footer={"text": f"선택됨: {label}"[:2048]})
    rows = []
    for row in msg.get("components") or []:
        rows.append({"type": 1, "components": [dict(c, disabled=True) for c in row.get("components") or []]})
    link = f"https://discord.com/channels/{it.get('guild_id', '@me')}/{it.get('channel_id', '')}/{msg.get('id', '')}"
    relay(embed.get("title", ""), label, f"{user.get('global_name') or user.get('username', '?')}({user.get('id', '')})", link)
    return {"type": UPDATE, "data": {"embeds": [embed], "components": rows}}
