from pathlib import Path

p = Path(r"C:\HCM Airfare\src\airfare_management\ai_agent\ui_knowledge.py")
s = p.read_text(encoding="utf-8")


def rep(old: str, new: str) -> None:
    global s
    assert s.count(old) == 1, old[:80]
    s = s.replace(old, new)


rep(
    '''    if expr.startswith("`") and expr.endswith("`"):
        return re.sub(r"\\$\\{[^}]*\\}", "…", expr[1:-1])
    return ""
''',
    '''    if expr.startswith("`") and expr.endswith("`"):
        return re.sub(r"\\$\\{[^}]*\\}", "…", expr[1:-1])
    if "?" in expr and ":" in expr:
        options = [a or b for a, b in re.findall(r'"([^"]{2,})"|\\bt\\(\\s*"([\\w.-]+)"\\s*\\)', expr)]
        texts = [msgs.get(o, o) if "." in o and " " not in o else o for o in options]
        return " / ".join(dict.fromkeys(t for t in texts if t))
    return ""
''',
)

old_start = s.index("    tab_labels = _tab_labels(src, msgs)\n    title = subtitle = \"\"")
old_end = s.index("    return ScreenDoc(\n        route=route,")
s = (
    s[:old_start]
    + '''    tab_labels = _tab_labels(src, msgs)
    title = subtitle = ""
    tabs: list[tuple[str, list[_Section]]] = [("", [_Section(title="Overview")])]
    dialogs: list[_Section] = []
    seen_buttons: set[str] = set()
    cur = tabs[0][1][0]

    for source in [src, *(extra_sources or [])]:
        dialog_until = -1
        resume = cur
        for kind, pos, attrs, inner in sorted(_events(source, msgs), key=lambda e: e[1]):
            if dialog_until >= 0 and pos > dialog_until:
                dialog_until, cur = -1, resume
            in_dialog = dialog_until >= 0
            if kind == "tab":
                label = tab_labels.get(attrs["id"], attrs["id"].replace("-", " ").title())
                tabs.append((label, [_Section(title="Overview")]))
                cur = resume = tabs[-1][1][0]
            elif kind == "PageHeader" and not title:
                title, subtitle = attrs.get("title", ""), attrs.get("subtitle", "")
            elif kind == "Dialog":
                end = source.find("</Dialog>", pos)
                if not in_dialog:
                    resume = cur
                dialog_until = end if end > 0 else len(source)
                cur = _Section(
                    title=f"Dialog: {attrs.get('title') or 'pop-up'}",
                    description=attrs.get("description", ""),
                )
                dialogs.append(cur)
            elif kind == "CardTitle" and inner:
                cur = _Section(title=inner)
                (dialogs if in_dialog else tabs[-1][1]).append(cur)
                if not in_dialog:
                    resume = cur
            elif kind == "CardDescription" and inner:
                cur.description = (cur.description + " " + inner).strip()
            elif kind == "Field" and attrs.get("label"):
                pair = (attrs["label"], attrs.get("hint", ""))
                if pair not in cur.fields:
                    cur.fields.append(pair)
            elif kind == "Button":
                label = inner or attrs.get("aria-label", "") or attrs.get("title", "")
                key = f"{id(cur)}:{label.casefold()}"
                if label.casefold() not in _SKIP_BUTTONS and len(label) <= 60 and key not in seen_buttons:
                    seen_buttons.add(key)
                    cur.buttons.append(label)
            elif kind == "TH" and inner and inner not in cur.columns:
                cur.columns.append(inner)
    if dialogs:
        tabs.append(("Pop-up windows (dialogs)", dialogs))
'''
    + s[old_end:]
)
rep(
    '''            lines += ["", f"## Tab: {tab_name}" if tab_name else "## Main"]''',
    '''            heading = tab_name if tab_name.startswith("Pop-up") else f"Tab: {tab_name}"
            lines += ["", f"## {heading}" if tab_name else "## Main"]''',
)
p.write_text(s, encoding="utf-8")
print("ok")
