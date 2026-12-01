"""Screen knowledge read from the ATLAS web app source: every screen, tab, section, field and button.

The web app is the source of truth for what users see, so the assistant learns screen names,
tab names, field labels with their hints, button captions and table columns straight from the
``.tsx`` pages at every help-library sync. Nothing is hand-maintained, so it never goes stale.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

_PAIR = re.compile(r'"([\w.-]+)":\s*"((?:[^"\\]|\\.)*)"')
_T_CALL = re.compile(r'^t\(\s*"([\w.-]+)"\s*(?:,[^)]*)?\)$')
_STRING = re.compile(r'^"((?:[^"\\]|\\.)*)"$|^\'((?:[^\'\\]|\\.)*)\'$')
_TAB_ITEM = re.compile(r'\{\s*id:\s*"([\w-]+)",\s*label:\s*(t\(\s*"[\w.-]+"\s*\)|"[^"]*")')
_TAB_MARK = re.compile(r'\btab\s*===\s*"([\w-]+)"\s*&&\s*\(')
_LIT = r'(?:t\(\s*"[\w.-]+"\s*\)|"[^"]*")'
_TERNARY = re.compile(r"^[^\"'`?]*\?\s*(" + _LIT + r")\s*:\s*(" + _LIT + r")\s*$")
_TAG = re.compile(r"<(PageHeader|CardTitle|CardDescription|Field|Button|TH|Dialog)\b")
_NAV_ITEM = re.compile(r'href:\s*"(/[\w/-]*)",\s*labelKey:\s*"([\w.]+)"')
# Feature folders (dashboard/work-inbox) hold screen content; ui/ is generic building blocks.
_COMPONENT_IMPORT = re.compile(r'from\s+"@/components/((?!ui/)[\w-]+(?:/[\w-]+)?)"')
_ENTITIES = {"&apos;": "'", "&quot;": '"', "&amp;": "&", "&gt;": ">", "&lt;": "<", "&nbsp;": " "}
POPUPS = "Pop-up windows (dialogs)"
_SKIP_BUTTONS = frozenset({"", "x", "×", "…", "...", "-", "+"})


def load_messages(messages_path: Path) -> dict[str, str]:
    """English UI strings keyed by i18n key (the part before ``const ar``)."""
    if not messages_path.is_file():
        return {}
    english = messages_path.read_text(encoding="utf-8").split("const ar", 1)[0]
    return {k: v.replace('\\"', '"').replace("\\n", " ") for k, v in _PAIR.findall(english)}


def _matching(src: str, start: int, open_ch: str, close_ch: str) -> int:
    """Index just past the bracket that closes ``src[start]`` (strings and templates skipped)."""
    depth = 0
    i = start
    quote = ""
    while i < len(src):
        ch = src[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = ""
        elif ch in "\"'`":
            quote = ch
        elif ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return len(src)


def _expr_text(expr: str, msgs: dict[str, str]) -> str:
    expr = expr.strip()
    t_call = _T_CALL.match(expr)
    if t_call:
        return msgs.get(t_call.group(1), "")
    string = _STRING.match(expr)
    if string:
        return string.group(1) if string.group(1) is not None else string.group(2) or ""
    if expr.startswith("`") and expr.endswith("`"):
        return re.sub(r"\$\{[^}]*\}", "…", expr[1:-1])
    ternary = _TERNARY.match(expr)
    if ternary:
        options = [_expr_text(part, msgs) for part in ternary.groups()]
        return " / ".join(dict.fromkeys(o for o in options if o))
    return ""


def _clean(text: str) -> str:
    for entity, char in _ENTITIES.items():
        text = text.replace(entity, char)
    return re.sub(r"\s+", " ", text).strip(" ·:")


def jsx_text(inner: str, msgs: dict[str, str]) -> str:
    """Visible text of a JSX fragment: literal text plus t("…") strings; other expressions dropped."""
    out: list[str] = []
    i = 0
    while i < len(inner):
        ch = inner[i]
        if ch == "{":
            end = _matching(inner, i, "{", "}")
            out.append(_expr_text(inner[i + 1 : end - 1], msgs))
            i = end
        elif ch == "<":
            end = inner.find(">", i)
            if end < 0:
                break
            if inner.startswith("<code", i) or inner.startswith("</code", i):
                out.append("")
            i = end + 1
        else:
            out.append(ch)
            i += 1
    return _clean("".join(out))


def parse_attrs(src: str, pos: int) -> tuple[dict[str, str], int, bool]:
    """Attributes of a JSX tag starting at ``pos`` (just after the tag name).

    Returns (raw values, index after the tag, self_closing).
    """
    attrs: dict[str, str] = {}
    i = pos
    while i < len(src):
        while i < len(src) and src[i].isspace():
            i += 1
        if src.startswith("/>", i):
            return attrs, i + 2, True
        if i >= len(src) or src[i] == ">":
            return attrs, i + 1, False
        if src[i] == "{":
            i = _matching(src, i, "{", "}")
            continue
        name_match = re.match(r"[\w:-]+", src[i:])
        if not name_match:
            i += 1
            continue
        name = name_match.group(0)
        i += len(name)
        if i < len(src) and src[i] == "=":
            i += 1
            if src[i] in "\"'":
                end = src.index(src[i], i + 1)
                attrs[name] = src[i : end + 1]
                i = end + 1
            elif src[i] == "{":
                end = _matching(src, i, "{", "}")
                attrs[name] = src[i + 1 : end - 1]
                i = end
        else:
            attrs[name] = "true"
    return attrs, len(src), True


@dataclass
class _Section:
    title: str
    description: str = ""
    fields: list[tuple[str, str]] = field(default_factory=list)
    buttons: list[str] = field(default_factory=list)
    columns: list[str] = field(default_factory=list)

    def empty(self) -> bool:
        return not (self.description or self.fields or self.buttons or self.columns)

    def lines(self) -> list[str]:
        out = [f"### {self.title}"]
        if self.description:
            out.append(self.description)
        if self.fields:
            out.append("Fields:")
            out += [f"- {label}" + (f": {hint}" if hint else "") for label, hint in self.fields]
        if self.buttons:
            out.append("Buttons: " + ", ".join(self.buttons))
        if self.columns:
            out.append("Table columns: " + ", ".join(self.columns))
        return out


@dataclass
class ScreenDoc:
    route: str
    title: str
    subtitle: str
    menu: str
    tabs: list[tuple[str, list[_Section]]]

    def markdown(self) -> str:
        where = f"Menu: {self.menu}. " if self.menu else ""
        lines = [
            f"# Screen: {self.title}",
            "",
            f"{where}Address {self.route}. {self.subtitle}".strip(),
        ]
        tab_names = [name for name, _ in self.tabs if name and name != POPUPS]
        if tab_names:
            lines.append("Tabs on this screen: " + ", ".join(tab_names) + ".")
        for tab_name, sections in self.tabs:
            kept = [s for s in sections if not s.empty()]
            if not kept:
                continue
            heading = tab_name if tab_name == POPUPS else f"Tab: {tab_name}" if tab_name else "Main"
            lines += ["", f"## {heading}"]
            for section in kept:
                lines += ["", *section.lines()]
        return "\n".join(lines)


def _events(src: str, msgs: dict[str, str]) -> Iterator[tuple[str, int, dict[str, str], str]]:
    for match in _TAB_MARK.finditer(src):
        yield "tab", match.start(), {"id": match.group(1)}, ""
    for match in _TAG.finditer(src):
        tag = match.group(1)
        attrs, after, closed = parse_attrs(src, match.end())
        inner = ""
        if not closed:
            end = src.find(f"</{tag}>", after)
            if end > 0:
                inner = jsx_text(src[after:end], msgs)
        values = {k: _expr_text(v, msgs) if not v.startswith('"') else v[1:-1] for k, v in attrs.items()}
        values = {k: _clean(v) for k, v in values.items()}
        yield tag, match.start(), values, inner


def _tab_labels(src: str, msgs: dict[str, str]) -> dict[str, str]:
    return {tab_id: _clean(_expr_text(label, msgs)) for tab_id, label in _TAB_ITEM.findall(src)}


def extract_screen(
    src: str,
    *,
    route: str,
    msgs: dict[str, str],
    menu: str = "",
    extra_sources: list[str] | None = None,
) -> ScreenDoc:
    """Build the screen description from one page source (plus shared components it renders)."""
    tab_labels = _tab_labels(src, msgs)
    title = subtitle = ""
    tabs: list[tuple[str, list[_Section]]] = [("", [_Section(title="Overview")])]
    popups: list[_Section] = []
    seen_buttons: set[str] = set()
    dialog_until = -1

    def current() -> _Section:
        return popups[-1] if dialog_until >= 0 else tabs[-1][1][-1]

    for source in [src, *(extra_sources or [])]:
        dialog_until = -1
        for kind, pos, attrs, inner in sorted(_events(source, msgs), key=lambda e: e[1]):
            if dialog_until >= 0 and pos >= dialog_until:
                dialog_until = -1
            if kind == "tab":
                label = tab_labels.get(attrs["id"], attrs["id"].replace("-", " ").title())
                tabs.append((label, [_Section(title="Overview")]))
            elif kind == "PageHeader" and not title:
                title, subtitle = attrs.get("title", ""), attrs.get("subtitle", "")
            elif kind == "CardTitle" and inner:
                if dialog_until >= 0:
                    popups.append(_Section(title=f"{popups[-1].title}: {inner}"))
                else:
                    tabs[-1][1].append(_Section(title=inner))
            elif kind == "CardDescription" and inner:
                section = current()
                section.description = (section.description + " " + inner).strip()
            elif kind == "Dialog":
                close = source.find("</Dialog>", pos)
                if attrs.get("title") and close > 0:
                    popups.append(_Section(title=attrs["title"], description=attrs.get("description", "")))
                    dialog_until = close
            elif kind == "Field" and re.search(r"\w", attrs.get("label", "")):
                pair = (attrs["label"], attrs.get("hint", ""))
                if pair not in current().fields:
                    current().fields.append(pair)
            elif kind == "Button":
                label = inner or attrs.get("aria-label", "") or attrs.get("title", "")
                key = f"{len(tabs)}:{len(popups) if dialog_until >= 0 else 0}:{label.casefold()}"
                if label.casefold() not in _SKIP_BUTTONS and len(label) <= 60 and key not in seen_buttons:
                    seen_buttons.add(key)
                    current().buttons.append(label)
            elif kind == "TH" and inner and inner not in current().columns:
                current().columns.append(inner)
    if popups:
        tabs.append((POPUPS, popups))
    return ScreenDoc(
        route=route,
        title=title or menu or route.strip("/").replace("-", " ").title(),
        subtitle=subtitle,
        menu=menu,
        tabs=tabs,
    )


def menu_labels(frontend_root: Path, msgs: dict[str, str]) -> dict[str, str]:
    shell = frontend_root / "components" / "layout" / "app-shell.tsx"
    if not shell.is_file():
        return {}
    text = shell.read_text(encoding="utf-8")
    return {href: msgs.get(key, "") for href, key in _NAV_ITEM.findall(text)}


def build_screen_sources(frontend_root: Path, messages_path: Path) -> list[tuple[str, str]]:
    """(label, markdown) for every screen under ``app/(app)``; label = ``system/screens/<route>``."""
    app_dir = frontend_root / "app" / "(app)"
    if not app_dir.is_dir():
        return []
    msgs = load_messages(messages_path)
    menu = menu_labels(frontend_root, msgs)
    sources: list[tuple[str, str]] = []
    for page in sorted(app_dir.rglob("page.tsx")):
        rel = page.parent.relative_to(app_dir).as_posix()
        route = "/" + rel if rel != "." else "/"
        src = page.read_text(encoding="utf-8")
        extras: list[str] = []
        for name in dict.fromkeys(_COMPONENT_IMPORT.findall(src)):
            candidate = frontend_root / "components" / f"{name}.tsx"
            if candidate.is_file():
                extras.append(candidate.read_text(encoding="utf-8"))
        doc = extract_screen(src, route=route, msgs=msgs, menu=menu.get(route, ""), extra_sources=extras)
        sources.append((f"system/screens{route}", doc.markdown()))
    return sources
