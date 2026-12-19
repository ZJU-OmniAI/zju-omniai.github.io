#!/usr/bin/env python3
"""Generate blog posts from Markdown files kept in other GitHub repositories.

    python3 tools/sync_github_posts.py          # sync every post that has a "source"
    python3 tools/sync_github_posts.py SLUG ...  # only these posts

Some surveys are written directly in a repository (for example the Chinese
README of ZJU-OmniAI/Awesome-Closed-Loop-VLA). The repository stays the place
where they are written and maintained; the blog shows a copy. A post in
blog/posts.json opts in with

    "source": {"repo": "ZJU-OmniAI/Awesome-Closed-Loop-VLA", "file": "README_zh.md", "en": "README.md"}

("en", optional, is the English version of the same text; "ref" defaults to
the default branch). For each such post this script

1. renders the file with GitHub's own Markdown renderer (the same HTML as on
   github.com: tables, alerts, emoji, math, Mermaid);
2. copies the images it uses into blog/<slug>/assets/ (wide images are scaled
   to 1600 px), so the post loads from github.io only, which also works in
   mainland China where raw.githubusercontent.com often does not;
3. points other relative links (docs, PDF, LICENSE ...) to the file on GitHub;
4. writes blog/<slug>/index.html (and, with "en", blog/<slug>/en/index.html,
   with a 中文 / English switch on both) in the blog's article layout, math
   rendered by KaTeX and diagrams by Mermaid, both served from blog/vendor/.
   The English page uses title_en, subtitle_en and summary_en from posts.json;
5. runs tools/build_blog.py, which adds the lab bar and footer and rebuilds
   the post list and RSS.

The first line "# Title" and the language switch line are dropped (the page
header shows the title). Everything else is kept as written. Set GITHUB_TOKEN
(or GH_TOKEN) to avoid the low rate limit for anonymous API calls.
"""
from __future__ import annotations

import html
import io
import json
import os
import posixpath
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_blog  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
BLOG = ROOT / 'blog'
DATA = BLOG / 'posts.json'
API = 'https://api.github.com/'
RAW = 'https://raw.githubusercontent.com/'
KATEX = 'katex-0.16.11'
MERMAID = 'mermaid-11.4.1'
MAX_W = 1600
IMAGE_EXT = {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.svg'}

Post = dict[str, Any]


# ------------------------------------------------------------------ GitHub access

def _request(url: str, data: bytes | None = None, accept: str = 'application/vnd.github+json') -> bytes:
    headers = {'Accept': accept, 'User-Agent': 'zju-omniai-blog-sync', 'X-GitHub-Api-Version': '2022-11-28'}
    token = os.environ.get('GITHUB_TOKEN') or os.environ.get('GH_TOKEN')
    if token and url.startswith(API):
        headers['Authorization'] = f'Bearer {token}'
    if data is not None:
        headers['Content-Type'] = 'application/json'
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def api(path: str) -> Any:
    return json.loads(_request(API + path))


def render_markdown(text: str, repo: str) -> str:
    body = json.dumps({'text': text, 'mode': 'gfm', 'context': repo}).encode()
    return _request(API + 'markdown', data=body, accept='text/html').decode('utf-8')


# ------------------------------------------------------------------ Markdown and HTML

def strip_header(md: str) -> str:
    """Drop the leading '# Title' and the language switch line; keep everything else."""
    lines = md.splitlines()
    out: list[str] = []
    dropped_title = False
    for i, line in enumerate(lines):
        s = line.strip()
        if not dropped_title and not out and s.startswith('# '):
            dropped_title = True
            continue
        if i < 8 and 'English' in s and ('中文' in s or 'Chinese' in s) and '|' in s:
            continue
        if not out and not s:
            continue
        out.append(line)
    return '\n'.join(out) + '\n'


def slugify(text: str) -> str:
    """GitHub's heading anchors: lower case, punctuation removed, spaces to hyphens."""
    s = html.unescape(re.sub(r'<[^>]+>', '', text)).strip().lower()
    s = re.sub(r'[^\w\- ]', '', s)
    return s.replace(' ', '-')


def add_heading_ids(doc: str) -> str:
    seen: dict[str, int] = {}

    def fix(m: re.Match[str]) -> str:
        level, attrs, inner = m.group(1), m.group(2), m.group(3)
        base = slugify(inner)
        n = seen.get(base, 0)
        seen[base] = n + 1
        hid = base if n == 0 else f'{base}-{n}'
        attrs = re.sub(r'\s*id="[^"]*"', '', attrs)
        return (f'<h{level}{attrs} id="{html.escape(hid, quote=True)}">{inner}'
                f'<a class="anchor" href="#{html.escape(urllib.parse.quote(hid), quote=True)}" aria-label="链接到本节">#</a></h{level}>')

    return re.sub(r'<h([1-6])([^>]*)>(.*?)</h\1>', fix, doc, flags=re.S)


def convert_mermaid(doc: str) -> str:
    def fix(m: re.Match[str]) -> str:
        plain = re.search(r'data-plain="(.*?)"', m.group(0), re.S)
        code = plain.group(1) if plain else ''
        return f'<pre class="mermaid">{code}</pre>'
    return re.sub(r'<section class="js-render-needs-enrichment[^"]*"[^>]*data-type="mermaid".*?</section>', fix, doc, flags=re.S)


def convert_math(doc: str) -> str:
    def fix(m: re.Match[str]) -> str:
        display = 'js-display-math' in m.group(1)
        return f'<span class="math{" math-display" if display else ""}">{m.group(2)}</span>'
    return re.sub(r'<math-renderer([^>]*)>(.*?)</math-renderer>', fix, doc, flags=re.S)


class Assets:
    """Copies the images a post uses into blog/<slug>/assets/, once per source version."""

    def __init__(self, post: Post, repo: str, ref: str, tree: dict[str, str]) -> None:
        self.dir = BLOG / post['slug'] / 'assets'
        self.repo, self.ref, self.tree = repo, ref, tree
        self.manifest_path = self.dir / 'sources.json'
        self.manifest: dict[str, dict[str, str]] = (
            json.loads(self.manifest_path.read_text()) if self.manifest_path.exists() else {})
        self.used: set[str] = set()

    def local(self, path: str, prefix: str = '') -> str | None:
        """Relative URL of the local copy of repository file `path`, or None if it is not in the repository."""
        sha = self.tree.get(path)
        if sha is None:
            return None
        known = self.manifest.get(path)
        if known and known['sha'] == sha and (self.dir / known['name']).exists():
            self.used.add(known['name'])
            return prefix + 'assets/' + urllib.parse.quote(known['name'])
        data = _request(RAW + f'{self.repo}/{self.ref}/' + urllib.parse.quote(path))
        name = path.replace('/', '-')
        ext = posixpath.splitext(name)[1].lower()
        if ext in {'.png', '.jpg', '.jpeg', '.webp'}:
            im = Image.open(io.BytesIO(data))
            changed = False
            if im.width > MAX_W:
                im = im.resize((MAX_W, round(im.height * MAX_W / im.width)), Image.LANCZOS)
                changed = True
            opaque = im.mode in ('RGB', 'L') or (im.mode in ('RGBA', 'LA') and im.getextrema()[-1][0] == 255)
            if ext == '.png' and opaque and len(data) > 400_000:
                name, changed = posixpath.splitext(name)[0] + '.jpg', True
            if changed:
                buf = io.BytesIO()
                if name.endswith('.jpg'):
                    im.convert('RGB').save(buf, 'JPEG', quality=86, optimize=True, progressive=True)
                else:
                    im.save(buf, 'PNG', optimize=True)
                data = buf.getvalue()
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / name).write_bytes(data)
        self.manifest[path] = {'sha': sha, 'name': name}
        self.used.add(name)
        return prefix + 'assets/' + urllib.parse.quote(name)

    def finish(self) -> None:
        self.manifest = {p: v for p, v in self.manifest.items() if v['name'] in self.used}
        if not self.dir.exists():
            return
        for f in self.dir.iterdir():
            if f.name != 'sources.json' and f.name not in self.used:
                f.unlink()
        self.manifest_path.write_text(json.dumps(self.manifest, ensure_ascii=False, indent=1, sort_keys=True) + '\n')


def rewrite_links(doc: str, repo: str, ref: str, file: str, assets: Assets, prefix: str = '') -> str:
    base = posixpath.dirname(file)

    def fix(m: re.Match[str]) -> str:
        attr, url = m.group(1), html.unescape(m.group(2))
        if re.match(r'^([a-z][a-z0-9+.-]*:|//|#)', url, re.I) or not url:
            return m.group(0)
        cut = re.search(r'[?#]', url)
        path_part, sep, rest = (url[:cut.start()], cut.group(0), url[cut.end():]) if cut else (url, '', '')
        path =posixpath.normpath(posixpath.join(base, urllib.parse.unquote(path_part))).lstrip('/')
        if posixpath.splitext(path)[1].lower() in IMAGE_EXT and not sep:
            loc = assets.local(path, prefix)
            if loc:
                return f'{attr}="{html.escape(loc, quote=True)}"'
        kind = 'tree' if path_part.endswith('/') else 'blob'
        target = f'https://github.com/{repo}/{kind}/{ref}/{urllib.parse.quote(path)}' + (sep + rest if sep else '')
        return f'{attr}="{html.escape(target, quote=True)}"'

    return re.sub(r'\b(href|src)="([^"]*)"', fix, doc)


def tidy(doc: str) -> str:
    doc = doc.replace('id="user-content-', 'id="').replace('name="user-content-', 'name="')
    doc = re.sub(r'<img ', '<img loading="lazy" decoding="async" ', doc)
    doc = re.sub(r'<table\b([^>]*)>', r'<div class="table"><table\1>', doc)
    doc = doc.replace('</table>', '</table></div>')
    doc = re.sub(r' dir="auto"', '', doc)
    return doc


# ------------------------------------------------------------------ page

PAGE_CSS = """
:root{--bg:#F8FBFF;--surface:#FFFFFF;--sunk:#EEF4FC;--line:#DCE6F3;--ink:#0B2447;--body:#2C4563;--muted:#6A819F;
--brand:#0B6BE0;--brand-ink:#0549A0;--brand-soft:#E6F0FD;--code:#F2F6FC;
--note:#0B6BE0;--tip:#1C8754;--important:#5B4CC4;--warning:#B5830C;--caution:#C0453B;
--sans:-apple-system,BlinkMacSystemFont,"PingFang SC","Hiragino Sans GB","Microsoft YaHei","Noto Sans SC",sans-serif;
--serif:"Source Serif 4","Songti SC","STSong","Noto Serif SC",Georgia,serif;
--mono:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;color-scheme:light}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#0B1322;--surface:#111D31;--sunk:#14223A;--line:#24395C;
--ink:#EAF2FF;--body:#C3D1E4;--muted:#8398B6;--brand:#69C0FF;--brand-ink:#A3E3FF;--brand-soft:#16294A;--code:#14223A;
--note:#69C0FF;--tip:#41BE7E;--important:#9086F2;--warning:#E1AE48;--caution:#E8776D;color-scheme:dark}}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{margin:0;background:var(--bg);color:var(--body);font:16.5px/1.85 var(--sans);-webkit-font-smoothing:antialiased}
.col{max-width:820px;margin:0 auto;padding-left:max(16px,env(safe-area-inset-left,0px));padding-right:max(16px,env(safe-area-inset-right,0px))}
a{color:var(--brand);text-decoration:none}a:hover{text-decoration:underline}
header.ph{background:var(--surface);border-bottom:1px solid var(--line);padding:56px 0 36px}
.top{display:flex;align-items:center;justify-content:space-between;gap:12px;margin:0 0 12px}
.kicker{margin:0;font-size:13px;font-weight:700;letter-spacing:.14em;color:var(--brand)}
.lang{display:inline-flex;border:1px solid var(--line);border-radius:999px;padding:2px;background:var(--bg);font-size:13px;font-weight:600}
.lang a,.lang span{padding:2px 12px;border-radius:999px;color:var(--muted)}
.lang span{background:var(--ink);color:var(--surface)}
.lang a:hover{color:var(--brand);text-decoration:none}
header.ph h1{margin:0;color:var(--ink);font-family:var(--serif);font-size:clamp(30px,4.6vw,46px);line-height:1.18;letter-spacing:-.01em;text-wrap:balance}
header.ph .sub{margin:14px 0 0;color:var(--ink);font-size:clamp(17px,2.2vw,20px);line-height:1.6}
header.ph .meta{margin:16px 0 0;color:var(--muted);font-size:14px}
.src{margin-top:28px}
.src .box{display:flex;flex-wrap:wrap;align-items:center;gap:12px 18px;padding:16px 18px;border:1px solid var(--line);border-radius:12px;background:var(--brand-soft);font-size:14.5px;line-height:1.7;color:var(--ink)}
.src .box svg{flex:none;width:22px;height:22px;fill:currentColor}
.src .box p{margin:0;flex:1 1 300px}
.src .btns{display:flex;gap:8px;flex-wrap:wrap}
.src .btn{display:inline-block;padding:4px 12px;border-radius:999px;border:1px solid var(--brand);color:var(--brand);font-weight:600;font-size:13.5px;white-space:nowrap}
.src .btn.solid{background:var(--brand);color:var(--surface)}
.src .btn:hover{text-decoration:none;filter:brightness(1.08)}
article.md{padding-top:12px;padding-bottom:24px;overflow-wrap:break-word}
.md h1,.md h2,.md h3,.md h4{color:var(--ink);line-height:1.4;scroll-margin-top:16px;position:relative}
.md h1{font-size:26px;margin:56px 0 16px;padding-bottom:8px;border-bottom:1px solid var(--line);font-family:var(--serif)}
.md h2{font-size:22px;margin:44px 0 14px;font-family:var(--serif)}
.md h1+h2{margin-top:24px}
.md h3{font-size:18.5px;margin:32px 0 10px}
.md h4{font-size:16.5px;margin:24px 0 8px}
.md .anchor{margin-left:.4em;color:var(--muted);opacity:0;font-weight:400;text-decoration:none}
.md h1:hover .anchor,.md h2:hover .anchor,.md h3:hover .anchor,.md h4:hover .anchor{opacity:1}
.md p,.md ul,.md ol,.md blockquote,.md .table,.md pre,.md details,.md .markdown-alert{margin:0 0 16px}
.md ul,.md ol{padding-left:1.6em}.md li+li{margin-top:4px}.md li>ul,.md li>ol{margin:4px 0 0}
.md strong{color:var(--ink)}
.md hr{border:0;border-top:1px solid var(--line);margin:36px 0}
.md img{max-width:100%;height:auto;border-radius:8px}
.md p>a>img:only-child,.md p>img:only-child{display:block;margin:8px auto;background:#fff;padding:6px;border:1px solid var(--line)}
.md img[src*="shields.io"],.md img[src*="awesome.re"]{display:inline;background:none;padding:0;border:0;border-radius:0;margin:0}
.md blockquote{padding:4px 0 4px 18px;border-left:3px solid var(--brand);color:var(--body)}
.md blockquote p{margin:6px 0}
.md code{font-family:var(--mono);font-size:.88em;background:var(--code);padding:.15em .4em;border-radius:5px}
.md pre{background:var(--code);border:1px solid var(--line);border-radius:10px;padding:14px 16px;overflow-x:auto;line-height:1.6}
.md pre code{background:none;padding:0;font-size:13.5px}
.md pre.mermaid{background:var(--surface);text-align:center;font-family:var(--sans);font-size:13px;color:var(--muted)}
.md pre.mermaid[data-processed]{color:inherit}
.md .table{overflow-x:auto;border:1px solid var(--line);border-radius:10px}
.md table{border-collapse:collapse;width:100%;font-size:14.5px;line-height:1.65}
.md th{background:var(--sunk);color:var(--ink);text-align:left;font-weight:700}
.md th,.md td{padding:9px 12px;border-bottom:1px solid var(--line);vertical-align:top}
.md td{min-width:96px}
.md tr:last-child td{border-bottom:0}
.md .math-display{display:block;overflow-x:auto;overflow-y:hidden;padding:6px 0;text-align:center}
.md details{border:1px solid var(--line);border-radius:10px;padding:8px 14px;background:var(--surface)}
.md summary{cursor:pointer;color:var(--ink);font-weight:600}
.md .markdown-alert{padding:10px 16px;border-left:4px solid var(--note);background:var(--surface);border-radius:0 10px 10px 0}
.md .markdown-alert-title{display:flex;align-items:center;gap:6px;font-weight:700;margin:0 0 4px;color:var(--note)}
.md .markdown-alert-title svg{fill:currentColor}
.md .markdown-alert-tip{border-color:var(--tip)}.md .markdown-alert-tip .markdown-alert-title{color:var(--tip)}
.md .markdown-alert-important{border-color:var(--important)}.md .markdown-alert-important .markdown-alert-title{color:var(--important)}
.md .markdown-alert-warning{border-color:var(--warning)}.md .markdown-alert-warning .markdown-alert-title{color:var(--warning)}
.md .markdown-alert-caution{border-color:var(--caution)}.md .markdown-alert-caution .markdown-alert-title{color:var(--caution)}
.md g-emoji{font-family:"Apple Color Emoji","Segoe UI Emoji",sans-serif}
.md .task-list-item{list-style:none}.md .task-list-item input{margin:0 .4em 0 -1.4em}
.endsrc{margin-top:8px;margin-bottom:8px}
@media (max-width:600px){body{font-size:16px}header.ph{padding:40px 0 28px}.md h1{font-size:23px}.md h2{font-size:20px}}
@media (prefers-reduced-motion:reduce){html{scroll-behavior:auto}}
"""

GITHUB_MARK = ('<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 '
               '0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 '
               '1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 '
               '2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 '
               '3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0016 8c0-4.42-3.58-8-8-8z"/></svg>')


def scripts(doc: str, vendor: str = '../vendor/') -> str:
    out = []
    if 'class="math' in doc:
        out.append(f'<link rel="stylesheet" href="{vendor}{KATEX}/katex.min.css">'
                   f'<script defer src="{vendor}{KATEX}/katex.min.js"></script>'
                   '<script>addEventListener("DOMContentLoaded",function(){if(!window.katex)return;'
                   'document.querySelectorAll(".md .math").forEach(function(el){var d=el.classList.contains("math-display"),'
                   't=el.textContent.trim();t=d?t.replace(/^\\$\\$|\\$\\$$/g,""):t.replace(/^\\$`?|`?\\$$/g,"");'
                   'try{katex.render(t,el,{displayMode:d,throwOnError:false,strict:false})}catch(e){}})});</script>')
    if 'class="mermaid"' in doc:
        out.append(f'<script defer src="{vendor}{MERMAID}/mermaid.min.js"></script>'
                   '<script>addEventListener("DOMContentLoaded",function(){if(!window.mermaid)return;'
                   'var dk=matchMedia("(prefers-color-scheme: dark)").matches;'
                   'mermaid.initialize({startOnLoad:false,securityLevel:"strict",theme:"base",'
                   'fontFamily:\'-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif\','
                   'themeVariables:dk?{background:"#111D31",primaryColor:"#16294A",primaryBorderColor:"#69C0FF",primaryTextColor:"#EAF2FF",'
                   'lineColor:"#8398B6",secondaryColor:"#14223A",tertiaryColor:"#111D31",edgeLabelBackground:"#111D31",clusterBkg:"#14223A",clusterBorder:"#24395C"}'
                   ':{background:"#FFFFFF",primaryColor:"#E6F0FD",primaryBorderColor:"#0B6BE0",primaryTextColor:"#0B2447",'
                   'lineColor:"#6A819F",secondaryColor:"#EEF4FC",tertiaryColor:"#FFFFFF",edgeLabelBackground:"#FFFFFF",clusterBkg:"#F2F6FC",clusterBorder:"#DCE6F3"}});'
                   'mermaid.run({querySelector:".md pre.mermaid"})});</script>')
    return '\n'.join(out)


PAGE_TEXT = {
    'zh': {'first': '首发', 'updated': '最近更新', 'by': '作者：', 'view': '在 GitHub 上查看',
           'synced': '本文同步自 GitHub 仓库 {repo}，随仓库内容更新。欢迎 Star，也欢迎提 Issue 或 Pull Request 补充论文与纠错。'},
    'en': {'first': 'First published', 'updated': 'Last updated', 'by': 'By ', 'view': 'View on GitHub',
           'synced': 'This article is kept in sync with the GitHub repository {repo}. Stars are welcome, and so are issues and pull requests that add papers or fix errors.'},
}


def page(p: Post, body: str, repo: str, src: dict[str, str], updated: str, lang: str = 'zh', bilingual: bool = False) -> str:
    e = build_blog.esc
    T = PAGE_TEXT[lang]
    meta = [f'{T["first"]} {build_blog.dotted(p["date"])}']
    if updated and updated != p['date']:
        meta.append(f'{T["updated"]} {build_blog.dotted(updated)}')
    meta.append(f'{T["by"]}{build_blog.authors_of(p, lang)}')
    repo_url = f'https://github.com/{repo}'
    file = src['en'] if lang == 'en' else src['file']
    box = (f'<div class="box">{GITHUB_MARK}<p>'
           + T['synced'].format(repo=f'<a href="{e(repo_url)}"><b>{e(repo)}</b></a>')
           + f'</p><span class="btns"><a class="btn solid" href="{e(repo_url)}/blob/{e(src["ref"])}/{e(file)}">{T["view"]}</a></span></div>')
    switch = ''
    if bilingual:
        switch = ('<nav class="lang" aria-label="语言 / Language">'
                  + ('<span aria-current="page">中文</span><a href="en/" hreflang="en" lang="en">English</a>' if lang == 'zh' else
                     '<a href="../" hreflang="zh-CN" lang="zh-CN">中文</a><span aria-current="page">English</span>')
                  + '</nav>')
    title, sub = build_blog.field(p, 'title', lang), build_blog.field(p, 'subtitle', lang)
    vendor = '../../vendor/' if lang == 'en' else '../vendor/'
    return f"""<!doctype html>
<html lang="{'en' if lang == 'en' else 'zh-CN'}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>{e(title)}</title>
<meta name="generator" content="tools/sync_github_posts.py from {e(repo)}/{e(file)}">
<style>{PAGE_CSS.strip()}</style>
</head>
<body>
<header class="ph"><div class="col">
<div class="top"><p class="kicker">{e(build_blog.type_of(p, lang))}</p>{switch}</div>
<h1>{e(title)}</h1>
{f'<p class="sub">{e(sub)}</p>' if sub else ''}
<p class="meta">{' · '.join(e(m) for m in meta)}</p>
</div></header>
<div class="src col">{box}</div>
<article class="md col">
{body}
</article>
<div class="endsrc src col">{box}</div>
{scripts(body, vendor)}
</body>
</html>
"""


# ------------------------------------------------------------------ main

def sync(p: Post) -> None:
    src: dict[str, str] = dict(p['source'])
    repo = src['repo']
    info = api(f'repos/{repo}')
    src.setdefault('ref', info['default_branch'])
    ref, file = src['ref'], src['file']
    tree = {t['path']: t['sha'] for t in api(f'repos/{repo}/git/trees/{urllib.parse.quote(ref)}?recursive=1')['tree']
            if t['type'] == 'blob'}
    if file not in tree:
        raise SystemExit(f'{repo} has no {file} on {ref}')
    assets = Assets(p, repo, ref, tree)
    langs = [('zh', file, '')] + ([('en', src['en'], '../')] if src.get('en') else [])
    for lang, f, prefix in langs:
        if f not in tree:
            raise SystemExit(f'{repo} has no {f} on {ref}')
        md = _request(RAW + f'{repo}/{ref}/{urllib.parse.quote(f)}').decode('utf-8')
        commits = api(f'repos/{repo}/commits?sha={urllib.parse.quote(ref)}&path={urllib.parse.quote(f)}&per_page=1')
        updated = commits[0]['commit']['committer']['date'][:10] if commits else ''
        doc = render_markdown(strip_header(md), repo)
        doc = convert_mermaid(doc)
        doc = convert_math(doc)
        doc = rewrite_links(doc, repo, ref, f, assets, prefix)
        doc = add_heading_ids(tidy(doc))
        out = BLOG / p['slug'] / ('en' if lang == 'en' else '') / 'index.html'
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(page(p, doc.strip(), repo, src, updated, lang, len(langs) > 1), encoding='utf-8')
        print(f'synced {p["slug"]} [{lang}] <- {repo}/{f} ({ref}, updated {updated})', file=sys.stderr)
    assets.finish()


def main() -> None:
    posts: list[Post] = json.loads(DATA.read_text(encoding='utf-8'))['posts']
    only = set(sys.argv[1:])
    todo = [p for p in posts if p.get('source') and (not only or p['slug'] in only)]
    if only - {p['slug'] for p in todo}:
        raise SystemExit(f'No synced post named {", ".join(sorted(only - {p["slug"] for p in todo}))}')
    for p in todo:
        sync(p)
    build_blog.main()


if __name__ == '__main__':
    main()
