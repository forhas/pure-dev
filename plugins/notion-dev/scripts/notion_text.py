"""Notion's page markdown (`markdown_version=v2`) as GitHub shows it. No I/O.

Tags GitHub does not know become plain Markdown, code stays as it is, and `@name` and `#12` become inert,
so that old text notifies nobody and links nothing by accident. What cannot come along (pictures behind
links that end, sub-pages, blocks Notion does not hand over) is counted, never dropped in silence.
"""
from collections import Counter
import re
import textwrap

import ticket_model as model

TAGS = set("""b i s u span mention date link-preview br p h1 h2 h3 h4 quote toggle ul ol li columns column tabs tab mail
callout todo equation table-of-contents image pdf file audio video bookmark embed external_object_instance page folder
database synced-block synced-block-reference custom-block table colgroup col tr th td unknown meeting-notes
meeting-notes-section-notes meeting-notes-section-summary meeting-notes-section-transcript""".split())
TAG_RE = re.compile(r'(?<!\\)<(/?)([a-z][a-z0-9_-]*)((?:\s+[a-z][\w-]*="[^"]*")*)\s*(/?)>')
ATTRIBUTE_RE = re.compile(r'([a-z][\w-]*)="([^"]*)"')
IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(([^()\s]+(?:\([^()\s]*\)[^()\s]*)*)\)")
FENCE_RE = re.compile(r"\s*(`{3,}|~{3,})")
SPAN_RE = re.compile(r"\\[\\`]|(?<!`)(`+)(?!`).+?(?<!`)\1(?!`)", re.S)
BLOCK_RE = re.compile(r"\s*(?:$|#{1,6}\s|>|[-*+]\s|\d+[.)]\s|</?[a-z])")
STARTS_RE = re.compile(r"\s*(?:$|#{1,6}\s|[>|]|[-*+]\s|\d+[.)]\s|```|~~~|\x00)")     # a block that needs a line of its own
CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
CODE_RE = re.compile("\x00([0-9]+)\x00")
MEDIA = ("image", "pdf", "file", "audio", "video")


class Code:
    """Takes the code out of a text, line by line, so that nothing else can change it."""

    def __init__(self):
        self.kept = []

    def keep(self, text):
        self.kept.append(text)
        return "\x00%d\x00" % (len(self.kept) - 1)

    def out(self, text):
        done, block, fence = [], [], ""
        for line in CONTROL_RE.sub("", text.replace("\r\n", "\n").replace("\r", "\n")).split("\n"):
            mark = FENCE_RE.match(line)
            if fence:
                done.append(self.keep(line))
                if mark and mark.group(1).startswith(fence) and not line.strip().strip(fence[0]):
                    fence = ""
            elif mark and not (mark.group(1)[0] == "`" and "`" in line.strip().lstrip("`")):
                done += self.spans(block) + [self.keep(line)]
                block, fence = [], mark.group(1)
            else:
                # A code span ends with its paragraph or list item: one that seems to go on is no code.
                if BLOCK_RE.match(line):
                    done += self.spans(block)
                    block = []
                block.append(line)
        return "\n".join(done + self.spans(block))

    def spans(self, lines):
        found = lambda m: "\n".join(map(self.keep, m.group().split("\n"))) if m.group(1) else m.group()
        return SPAN_RE.sub(found, "\n".join(lines)).split("\n") if lines else []

    def back(self, text):
        return CODE_RE.sub(lambda m: self.kept[int(m.group(1))], text)


def _inert(text):
    from recording import quiet
    return "\n".join(quiet(line.replace("<!--", "&lt;!--")) for line in text.split("\n"))


def inert(text):
    """Markdown that mentions nobody, links no issue and hides nothing; code and addresses stay."""
    code = Code()
    return code.back(_inert(code.out(text)))


def expiring(url):
    """Notion signs the addresses of its own files for an hour."""
    return not re.match(r"https?://", url) or bool(
        re.search(r"[?&]X-Amz-|//(?:prod-files-secure|[^/]*secure\.notion-static|file\.notion)", url))


def _tree(text):
    root = []
    stack, at = [("", root)], 0
    for tag in TAG_RE.finditer(text):
        end, name, attributes, alone = tag.groups()
        if name not in TAGS:
            continue
        stack[-1][1].append(text[at:tag.start()])
        at = tag.end()
        if end:
            depth = next((i for i in range(len(stack) - 1, 0, -1) if stack[i][0] == name), 0)
            if depth:
                del stack[depth:]
            continue
        node = (name, dict(ATTRIBUTE_RE.findall(attributes)), [])
        stack[-1][1].append(node)
        if not alone and name not in ("br", "col"):
            stack.append((name, node[2]))
    stack[-1][1].append(text[at:])
    return root


class _Render:
    def __init__(self, code, page_url, keys):
        self.code, self.page_url, self.keys, self.left = code, page_url, keys, Counter()

    def all(self, nodes):
        return "".join(self.text(node) if isinstance(node, str) else self.node(*node) for node in nodes)

    def text(self, text):
        return IMAGE_RE.sub(lambda m: self.stays(m.group(1)) if expiring(m.group(2)) else m.group(), text)

    def stays(self, name):
        self.left["files"] += 1
        return "[%s](%s) (a file in Notion)" % (name.strip() or "picture", self.page_url)

    def node(self, name, given, nodes):
        inner, url = self.all(nodes), given.get("url") or given.get("source") or ""
        block = lambda text: "\n\n" + text.strip("\n") + "\n\n"
        title, _, rest = inner.strip("\n").partition("\n\n")
        flat = " ".join(title.split())
        if name in ("b", "i", "s"):
            bare, sign = inner.strip(), {"b": "**", "i": "*", "s": "~~"}[name]
            return inner.replace(bare, sign + bare + sign, 1) if bare else inner
        if name == "br":
            return "<br>"
        if name == "mention":
            key = self.key(url)
            return key or (inner.strip().lstrip("@") if not url.startswith("http") else
                           "[%s](%s)" % (flat or "page in Notion", url)) or "somebody"
        if name == "date":
            return " – ".join(filter(None, (" ".join(filter(None, (given.get(side), given.get(side + "-time"))))
                                            for side in ("start", "end"))))
        if name == "link-preview":
            return url
        if name[0] == "h" and name[1:] in "1234":
            return block("#" * int(name[1]) + " " + " ".join(inner.split()))
        if name == "toggle":
            if re.match(r"h[1-4]$", given.get("heading", "")):
                return block("#" * int(given["heading"][1]) + " " + flat + "\n\n" + rest)
            return block("<details><summary>%s</summary>\n\n%s\n\n</details>" % (flat, rest))
        if name in ("quote", "callout"):
            icon, inner = given.get("icon") if name == "callout" else "", textwrap.dedent(inner).strip("\n")
            shown = (icon + ("\n\n" if STARTS_RE.match(inner) else " ") if icon else "") + inner
            return block("\n".join(("> " + line).rstrip() for line in shown.split("\n")))
        if name in ("ul", "ol"):
            items = [self.item("- " if name == "ul" else "1. ", self.all(node[2])) for node in nodes
                     if not isinstance(node, str) and node[0] == "li"]
            return block("\n".join(items))
        if name in ("li", "todo"):
            box = "[%s] " % ("x" if given.get("checked") == "true" else " ") if name == "todo" else ""
            return "\n" + self.item("- " + box, inner) + "\n"
        if name == "equation":
            return block("$$\n" + inner.strip() + "\n$$")
        if name in MEDIA:
            return block(self.stays(flat) if expiring(url) else "[%s](%s)" % (flat or url, url))
        if name in ("bookmark", "embed"):
            return block("[%s](%s)" % (flat or url, url))
        if name in ("page", "folder", "database"):
            if self.key(url):
                return block(self.key(url))
            self.left["pages"] += 1
            return block("[%s](%s) (a page in Notion)" % (flat or "page", url or self.page_url))
        if name in ("unknown", "custom-block"):
            self.left["unknown"] += 1
            return block("[A part that Notion did not hand over](%s)" % (url or self.page_url))
        if name == "table":
            return block(self.table(nodes))
        if name in ("table-of-contents", "colgroup", "col"):
            return ""
        return inner if name in ("u", "span", "tr", "th", "td") else block(inner)

    def key(self, url):
        ident = re.search(r"([0-9a-f]{32})(?:[?#]|$)", url.replace("-", ""))
        return self.keys.get(ident.group(1), "") if ident else ""

    def item(self, sign, text):
        title, _, rest = text.strip("\n").partition("\n\n")
        lines = [sign + " ".join(title.split())] + [("  " + (" " if sign[0] == "1" else "") + line).rstrip()
                                                    for line in (rest.split("\n") if rest else [])]
        return "\n".join(lines)

    def table(self, nodes):
        rows, waiting = [], list(nodes)
        while waiting:
            node = waiting.pop(0)
            if isinstance(node, str):
                continue
            if node[0] == "tr":
                rows.append([self.cell(self.all(c[2])) for c in node[2] if not isinstance(c, str) and c[0] in ("th", "td")])
            else:
                waiting = list(node[2]) + waiting
        width = max(map(len, rows), default=0)
        rows = ["| " + " | ".join(row + [""] * (width - len(row))) + " |" for row in rows]
        return "\n".join(rows[:1] + ["|" + " --- |" * width] + rows[1:]) if width else ""

    def cell(self, text):
        for found in CODE_RE.finditer(text):
            at = int(found.group(1))
            self.code.kept[at] = re.sub(r"(?<!\\)\|", r"\\|", self.code.kept[at])
        return re.sub(r"(?<!\\)\|", r"\\|", re.sub(r"\s*\n\s*", "<br>", text.strip()))


def closed(text):
    """The text with an end for a code fence that has none, so that a section can follow it."""
    follows = lambda body: "\n## Probe" in "\n" + body and any(
        name == "Probe" for name, _, _ in model._spans(body.split("\n")))
    for end in ("", "\n```", "\n~~~", "\n````", "\n`````"):
        if follows(text + end + "\n\n## Probe"):
            return text + end
    raise ValueError("a code block in its text has no end")


def convert(text, page_url="", keys=None):
    """(Markdown for GitHub, what stays in Notion as a Counter of files, pages and unknown).
    `keys`: page id without dashes -> ticket key, for mentions of other tickets."""
    code = Code()
    bare = code.out(re.sub(r"\[\^(https?://[^\]\s]+)\]", r"([source](\1))", text))
    render = _Render(code, page_url, keys or {})
    made = render.all(_tree(bare))
    made = re.sub(r"\\\[(" + model.KEY + r")\\\]", r"[\1]", made)
    made = re.sub(r"\n[ \t]*\n(?:[ \t]*\n)+", "\n\n", made).strip("\n").rstrip()
    return closed(code.back(_inert(made))), render.left
