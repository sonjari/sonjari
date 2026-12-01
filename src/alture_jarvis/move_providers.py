"""Personal export recipes. Only explicitly recognized conversation text is copied."""
from datetime import datetime

from . import move_archive, move_chatgpt

LINKS = {
    "chatgpt_export": "https://privacy.openai.com/",
    "claude_export": "https://support.claude.com/en/articles/9450526-export-your-claude-data",
    "gemini_export": "https://support.google.com/gemini/answer/16920332",
}
GUIDES = {
    "chatgpt": "개인정보 포털에서 직접 내보내기를 요청하고 받은 ZIP을 선택해 주세요.",
    "claude": "웹 또는 데스크톱의 설정 → 개인정보에서 내보내기를 요청하고 이메일로 받은 ZIP을 선택하세요.",
    "gemini": "Google 테이크아웃에서 내 활동 → Gemini 앱을 선택하세요. Gems는 Gemini 항목을 따로 선택하세요.",
}
PARSERS = {"chatgpt": move_chatgpt.PARSER, "claude": "claude/conversations-v1"}


def coverage(provider):
    if provider == "chatgpt":
        return move_chatgpt.COVERAGE
    fields = ["projects", "project_instructions", "memory"] if provider == "claude" else ["activity", "gemini", "gems"]
    rows = [dict(field=field, status="unverified", reason="확인 전") for field in fields]
    if provider == "claude":
        rows.append(dict(field="project_originals", status="omitted", reason="업로드한 원본 파일은 제외됩니다."))
    return rows


def claude_item(row, chosen, output, preview_id):
    # The personal-export help page confirms chat history, but promises no JSON schema.
    # Accept this shape only when present. Never infer project data or memories from it.
    messages = row.get("chat_messages")
    if not isinstance(messages, list) or "mapping" in row:
        raise ValueError("unsupported_format")
    ident = move_chatgpt.text_value(row.get("uuid"), 256)
    if not ident:
        raise ValueError("unsupported_format")
    title = move_chatgpt.text_value(row.get("name") or "", 2048)
    stamp = row.get("created_at")
    date = None
    if stamp is not None:
        try:
            date = datetime.fromisoformat(move_chatgpt.text_value(stamp, 64).replace("Z", "+00:00")).date().isoformat()
        except ValueError as exc:
            raise ValueError("unsupported_format") from exc
    write = output is not None and ident in chosen
    if write:
        output.write("\n")
        move_chatgpt.quote(output, title)
    excerpt = ""
    for message in messages:
        if not isinstance(message, dict) or message.get("sender") not in ("human", "assistant"):
            raise ValueError("unsupported_format")
        text = move_chatgpt.text_value(message.get("text", ""), move_archive.MAX_RECORD)
        if not text:
            parts = message.get("content", [])
            if not isinstance(parts, list) or any(not isinstance(p, dict) for p in parts):
                raise ValueError("unsupported_format")
            text = "\n".join(move_chatgpt.text_value(p.get("text"), move_archive.MAX_RECORD)
                             for p in parts if p.get("type") == "text")
        if ident == preview_id and not excerpt:
            excerpt = text[:160]
        if write:
            move_chatgpt.quote(output, message["sender"])
            move_chatgpt.quote(output, text)
    item = dict(id=ident, title=title, date=date, count=len(messages))
    if ident == preview_id:
        item["preview"] = excerpt
    return item


def read_export(provider, source, **kwargs):
    if provider == "claude":
        return move_chatgpt.read_export(source, row_reader=claude_item, **kwargs)
    if provider == "chatgpt":
        return move_chatgpt.read_export(source, **kwargs)
    raise ValueError("unsupported_format")


def gemini_scope(stream):
    detected = set()
    with move_archive.directory(stream) as archive:
        for info in move_archive.validated_members(archive):
            with archive.open(info) as member:
                for _ in move_archive.chunks(member):
                    pass
            if info.is_dir() or not info.file_size:
                continue
            parts = info.filename.casefold().split("/")
            if parts[:1] == ["takeout"]:
                parts = parts[1:]
            if len(parts) >= 3 and parts[0] in ("my activity", "내 활동") and parts[1] in ("gemini apps", "gemini 앱"):
                detected.add("activity")
            if len(parts) >= 2 and parts[0] == "gemini":
                detected.add("gemini")
    if not detected:
        raise ValueError("unsupported_format")
    rows = coverage("gemini")
    for row in rows:
        if row["field"] in detected:
            row.update(status="detected", reason="관련 폴더 발견 · 내용 변환은 지원 전")
    return rows
