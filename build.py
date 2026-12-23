"""Build OBS Studio Access. Needs only Python 3.11+, no extra packages.

python build.py
  - writes addon/doc/en/readme.html from README.md
  - writes obsAccess.pot, the translation template
  - compiles addon/locale/*/LC_MESSAGES/nvda.po into nvda.mo
  - packs everything into dist/obsAccess-<version>.nvda-addon
"""

import ast
import html
import re
import struct
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ADDON = ROOT / "addon"
DIST = ROOT / "dist"


def readManifest():
	values = {}
	for line in (ADDON / "manifest.ini").read_text(encoding="utf-8").splitlines():
		m = re.match(r'\s*(\w+)\s*=\s*"?(.*?)"?\s*$', line)
		if m:
			values[m.group(1)] = m.group(2)
	return values


# ----- README.md to readme.html -----

def inline(text):
	text = html.escape(text, quote=False)
	text = re.sub(r"`([^`]+)`", r"<code>\1</code>", text)
	text = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)
	text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', text)
	return text


def markdownToHtml(md, title):
	out, lines, i = [], md.splitlines(), 0
	while i < len(lines):
		line = lines[i]
		if not line.strip():
			i += 1
		elif line.startswith("```"):
			i += 1
			code = []
			while i < len(lines) and not lines[i].startswith("```"):
				code.append(html.escape(lines[i]))
				i += 1
			i += 1
			out.append("<pre><code>" + "\n".join(code) + "</code></pre>")
		elif m := re.match(r"(#{1,6})\s+(.*)", line):
			n = len(m.group(1))
			out.append(f"<h{n}>{inline(m.group(2))}</h{n}>")
			i += 1
		elif line.startswith("|"):
			rows = []
			while i < len(lines) and lines[i].startswith("|"):
				cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
				if not all(re.fullmatch(r":?-+:?", c) for c in cells):
					rows.append(cells)
				i += 1
			table = ["<table>", "<tr>" + "".join(f"<th>{inline(c)}</th>" for c in rows[0]) + "</tr>"]
			for r in rows[1:]:
				table.append("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>")
			table.append("</table>")
			out.append("\n".join(table))
		elif re.match(r"\s*(-|\d+\.)\s", line):
			ordered = bool(re.match(r"\s*\d+\.", line))
			items = []
			while i < len(lines) and re.match(r"\s*(-|\d+\.)\s", lines[i]):
				items.append("<li>" + inline(re.sub(r"\s*(-|\d+\.)\s+", "", lines[i], count=1)) + "</li>")
				i += 1
			tag = "ol" if ordered else "ul"
			out.append(f"<{tag}>" + "".join(items) + f"</{tag}>")
		else:
			para = []
			while i < len(lines) and lines[i].strip() and not re.match(r"(#|\||```|\s*(-|\d+\.)\s)", lines[i]):
				para.append(lines[i].strip())
				i += 1
			out.append("<p>" + inline(" ".join(para)) + "</p>")
	body = "\n".join(out)
	return (
		'<!DOCTYPE html>\n<html lang="en">\n<head><meta charset="utf-8">'
		f"<title>{html.escape(title)}</title></head>\n<body>\n{body}\n</body>\n</html>\n"
	)


# ----- translations -----

def potEscape(s):
	return s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def extractMessages():
	"""Find _("...") and ngettext("...", "...", n) calls, with # Translators: comments."""
	found = {}
	for path in sorted(ADDON.rglob("*.py")):
		source = path.read_text(encoding="utf-8")
		srcLines = source.splitlines()
		for node in ast.walk(ast.parse(source)):
			if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
				continue
			args = node.args
			if node.func.id == "_" and args and isinstance(args[0], ast.Constant) and isinstance(args[0].value, str):
				key = (args[0].value, None)
			elif (
				node.func.id == "ngettext" and len(args) >= 2
				and all(isinstance(a, ast.Constant) and isinstance(a.value, str) for a in args[:2])
			):
				key = (args[0].value, args[1].value)
			else:
				continue
			comment = None
			for back in range(1, 4):
				idx = node.lineno - 1 - back
				if idx >= 0 and "# Translators:" in srcLines[idx]:
					comment = srcLines[idx].split("# Translators:", 1)[1].strip()
					break
			entry = found.setdefault(key, {"refs": [], "comment": comment})
			entry["refs"].append(f"{path.relative_to(ROOT).as_posix()}:{node.lineno}")
			if comment and not entry["comment"]:
				entry["comment"] = comment
	return found


def writePot(messages, manifest):
	out = [
		"# Translation template for OBS Studio Access.",
		"# This file is covered by the GNU General Public License, version 2.",
		'msgid ""',
		'msgstr ""',
		f'"Project-Id-Version: obsAccess {manifest.get("version", "")}\\n"',
		'"MIME-Version: 1.0\\n"',
		'"Content-Type: text/plain; charset=UTF-8\\n"',
		'"Content-Transfer-Encoding: 8bit\\n"',
		"",
	]
	for (singular, plural), entry in messages.items():
		if entry["comment"]:
			out.append(f"#. Translators: {entry['comment']}")
		out.append("#: " + " ".join(entry["refs"]))
		if "{" in singular:
			out.append("#, python-brace-format")
		out.append(f'msgid "{potEscape(singular)}"')
		if plural is None:
			out.append('msgstr ""')
		else:
			out.append(f'msgid_plural "{potEscape(plural)}"')
			out.append('msgstr[0] ""')
			out.append('msgstr[1] ""')
		out.append("")
	(ROOT / "obsAccess.pot").write_text("\n".join(out), encoding="utf-8", newline="\n")


def parsePo(text):
	"""Small .po reader: returns {msgid or msgid\\0plural: msgstr or msgstr0\\0msgstr1...}."""
	def unquote(s):
		return ast.literal_eval(s)

	messages, cur, field, fuzzy = {}, {}, None, False

	def flush():
		nonlocal cur, fuzzy
		if "msgid" in cur and not fuzzy:
			if "msgid_plural" in cur:
				key = cur["msgid"] + "\0" + cur["msgid_plural"]
				forms = [cur[k] for k in sorted(k for k in cur if k.startswith("msgstr["))]
				if any(forms):
					messages[key] = "\0".join(forms)
			elif cur.get("msgstr") or cur["msgid"] == "":
				messages[cur["msgid"]] = cur.get("msgstr", "")
		cur, fuzzy = {}, False

	for raw in text.splitlines():
		line = raw.strip()
		if not line:
			flush()
			field = None
		elif line.startswith("#,") and "fuzzy" in line:
			fuzzy = True
		elif line.startswith("#"):
			continue
		elif line.startswith('"') and field:
			cur[field] += unquote(line)
		else:
			m = re.match(r"(msgid_plural|msgid|msgstr\[\d+\]|msgstr)\s+(\".*\")$", line)
			if m:
				if m.group(1) == "msgid" and "msgid" in cur:
					flush()
				field = m.group(1)
				cur[field] = unquote(m.group(2))
	flush()
	return messages


def writeMo(messages, path):
	keys = sorted(messages)
	ids = b"".join(k.encode("utf-8") + b"\0" for k in keys)
	strs = b"".join(messages[k].encode("utf-8") + b"\0" for k in keys)
	n = len(keys)
	keyStart = 7 * 4 + 16 * n
	valueStart = keyStart + len(ids)
	offsets, idPos, strPos = [], 0, 0
	for k in keys:
		kb, vb = k.encode("utf-8"), messages[k].encode("utf-8")
		offsets.append((len(kb), keyStart + idPos, len(vb), valueStart + strPos))
		idPos += len(kb) + 1
		strPos += len(vb) + 1
	data = struct.pack("Iiiiiii", 0x950412DE, 0, n, 7 * 4, 7 * 4 + n * 8, 0, 0)
	data += b"".join(struct.pack("ii", ln, off) for ln, off, _, _ in offsets)
	data += b"".join(struct.pack("ii", ln, off) for _, _, ln, off in offsets)
	path.write_bytes(data + ids + strs)


def main():
	manifest = readManifest()
	version = manifest["version"]

	readme = markdownToHtml((ROOT / "README.md").read_text(encoding="utf-8"), manifest.get("summary", "OBS Studio Access"))
	(ADDON / "doc" / "en").mkdir(parents=True, exist_ok=True)
	(ADDON / "doc" / "en" / "readme.html").write_text(readme, encoding="utf-8", newline="\n")

	messages = extractMessages()
	writePot(messages, manifest)

	compiled = {}
	for po in sorted(ADDON.glob("locale/*/LC_MESSAGES/nvda.po")):
		compiled[po.with_suffix(".mo")] = parsePo(po.read_text(encoding="utf-8"))

	DIST.mkdir(exist_ok=True)
	target = DIST / f"obsAccess-{version}.nvda-addon"
	with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
		for f in sorted(ADDON.rglob("*")):
			if f.is_dir() or "__pycache__" in f.parts or f.suffix in (".pyc", ".mo"):
				continue
			z.write(f, f.relative_to(ADDON).as_posix())
		for moPath, msgs in compiled.items():
			writeMo(msgs, moPath)
			z.write(moPath, moPath.relative_to(ADDON).as_posix())
		z.write(ROOT / "COPYING.txt", "COPYING.txt")

	print(f"Built {target.relative_to(ROOT)}")
	print(f"{len(messages)} translatable messages in obsAccess.pot")
	print(f"{len(compiled)} translations compiled")


if __name__ == "__main__":
	main()
