#!/usr/bin/env python3
"""Build the ZJU-OmniAI blog from blog/posts.json.

    python3 tools/build_blog.py

Each post is a folder blog/<slug>/ whose index.html is a complete, self-contained
page (with its own videos, images, styles). This script never rewrites a post's
content; it only adds, between omni-blog markers, things every post shares:

- in <head>: favicon, canonical URL, description and share-card (Open Graph) tags;
- a slim lab bar at the top (back to the blog, GitHub homepage);
- a footer at the bottom (date, authors, how to cite, newer/older post links).

It also makes Google Fonts load without blocking the page (they are slow or
blocked in mainland China; the posts fall back to system fonts), and writes
blog/index.html (the post list) and blog/feed.xml (RSS). Run it again after any
change to posts.json or a post; the result is the same however often it runs.
"""
from __future__ import annotations

import html
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
BLOG = ROOT / 'blog'
DATA = BLOG / 'posts.json'
CST = timezone(timedelta(hours=8))

Post = dict[str, Any]

# Logo: the perceive → reason → act → remember loop, clockwise from the top.
LOGO = ('<svg class="{cls}" viewBox="0 0 32 32" aria-hidden="true">'
        '<defs><linearGradient id="{gid}" x1="0" y1="0" x2="1" y2="1">'
        '<stop offset="0" stop-color="#0B6BE0"/><stop offset="1" stop-color="#5CC0FA"/></linearGradient></defs>'
        '<circle cx="16" cy="16" r="10.5" fill="none" stroke="url(#{gid})" stroke-width="3"/>'
        '<circle cx="16" cy="5.5" r="3.6" fill="#0B8A9A"/><circle cx="26.5" cy="16" r="3.6" fill="#1E5FD0"/>'
        '<circle cx="16" cy="26.5" r="3.6" fill="#1C8754"/><circle cx="5.5" cy="16" r="3.6" fill="#5B4CC4"/></svg>')

MARK = {
    'head': ('<!-- omni-blog:head (added by tools/build_blog.py) -->', '<!-- /omni-blog:head -->'),
    'bar': ('<!-- omni-blog:bar (added by tools/build_blog.py) -->', '<!-- /omni-blog:bar -->'),
    'foot': ('<!-- omni-blog:foot (added by tools/build_blog.py) -->', '<!-- /omni-blog:foot -->'),
}

# Styles for the shared bar and footer. Scoped under .omni-*, independent of the post's own CSS.
CHROME_CSS = """
body{margin:0}
.omni-bar{background:#0B2447;color:#EAF2FF;font:14px/1.4 -apple-system,BlinkMacSystemFont,"PingFang SC","Hiragino Sans GB","Microsoft YaHei","Noto Sans SC",sans-serif;position:relative;z-index:20}
.omni-bar-in{max-width:1120px;margin:0 auto;display:flex;align-items:center;gap:16px;padding:9px max(16px,env(safe-area-inset-right,0px)) 9px max(16px,env(safe-area-inset-left,0px))}
.omni-bar a{color:inherit;text-decoration:none}
.omni-bar .omni-brand{display:inline-flex;align-items:center;gap:8px;font-weight:700;letter-spacing:.01em;margin-right:auto}
.omni-bar .omni-brand em{font-style:normal;font-weight:500;color:#9FC3F0;padding-left:8px;border-left:1px solid #2C4A78}
.omni-bar .omni-logo{width:22px;height:22px;flex:none}
.omni-bar .omni-links{display:flex;gap:16px;color:#B7C7DD}
.omni-bar .omni-links a:hover{color:#FFFFFF}
@media (max-width:520px){.omni-bar .omni-links .omni-hide{display:none}}
.omni-foot{margin:56px 0 0;padding:28px max(16px,env(safe-area-inset-right,0px)) 40px max(16px,env(safe-area-inset-left,0px));background:#F2F6FC;border-top:1px solid #DCE6F3;color:#38526F;font:14px/1.75 -apple-system,BlinkMacSystemFont,"PingFang SC","Hiragino Sans GB","Microsoft YaHei","Noto Sans SC",sans-serif}
.omni-foot-in{max-width:740px;margin:0 auto;display:grid;gap:10px}
.omni-foot a{color:#0B6BE0;text-decoration:none}.omni-foot a:hover{text-decoration:underline}
.omni-foot .omni-cite{font-size:13px;color:#6A819F;word-break:break-all}
.omni-foot .omni-pn{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:6px}
.omni-foot .omni-pn a{display:block;padding:12px 14px;border:1px solid #DCE6F3;border-radius:10px;background:#FFFFFF;color:#0B2447}
.omni-foot .omni-pn a:hover{border-color:#0B6BE0;text-decoration:none}
.omni-foot .omni-pn small{display:block;color:#6A819F;font-size:12px}
.omni-foot .omni-pn .omni-older{grid-column:2;text-align:right}
.omni-foot .omni-nav{display:flex;flex-wrap:wrap;gap:6px 18px;margin-top:4px}
@media (prefers-color-scheme:dark){
.omni-foot{background:#0B1322;border-top-color:#24395C;color:#B7C7DD}
.omni-foot a{color:#69C0FF}.omni-foot .omni-cite,.omni-foot .omni-pn small{color:#8398B6}
.omni-foot .omni-pn a{background:#111D31;border-color:#24395C;color:#EAF2FF}}
"""

# ------------------------------------------------------------------ helpers

def esc(s: object) -> str:
    return html.escape(str(s), quote=True)


def dotted(date: str) -> str:
    return date.replace('-', '.')


TEAM = {'zh': 'OmniAI 团队', 'en': 'OmniAI Team'}
TYPE_EN = {'技术报告': 'Technical Report', '调研报告': 'Survey', '模型评测': 'Model Evaluation', '研究笔记': 'Research Notes',
           '论文解读': 'Paper Notes', '教程': 'Tutorial', '随笔': 'Essay'}


def has_en(p: Post) -> bool:
    """True when the post also has an English page at blog/<slug>/en/index.html."""
    return (BLOG / p['slug'] / 'en' / 'index.html').exists()


def field(p: Post, key: str, lang: str = 'zh') -> str:
    """A text field in the given language; English falls back to the Chinese value."""
    return str(p.get(f'{key}_en') or p.get(key) or '') if lang == 'en' else str(p.get(key) or '')


def authors_of(p: Post, lang: str = 'zh') -> str:
    names = [TEAM[lang] if a == TEAM['zh'] else a for a in (p.get('authors') or [TEAM['zh']])]
    return (', ' if lang == 'en' else '、').join(names)


def type_of(p: Post, lang: str = 'zh') -> str:
    return TYPE_EN.get(str(p['type']), str(p['type'])) if lang == 'en' else str(p['type'])


def full_title(p: Post, lang: str = 'zh') -> str:
    t, sub = field(p, 'title', lang), field(p, 'subtitle', lang)
    return f"{t} · {sub}" if sub else t


def replace_block(doc: str, key: str, content: str, insert_at: int) -> str:
    """Replace the marked block, or insert it at insert_at when the post has none yet."""
    start, end = MARK[key]
    block = f'{start}\n{content}\n{end}'
    if start in doc:
        a, b = doc.index(start), doc.index(end) + len(end)
        return doc[:a] + block + doc[b:]
    return doc[:insert_at] + block + '\n' + doc[insert_at:]


def head_pos(doc: str) -> int:
    for pat in (r'</title>', r'<meta charset[^>]*>', r'<head[^>]*>'):
        m = re.search(pat, doc, re.I)
        if m:
            return m.end()
    return 0


def bar_pos(doc: str) -> int:
    m = re.search(r'<body[^>]*>', doc, re.I)
    if m:
        return m.end()
    m = re.search(r'<(header|nav|main|article|section|div)[\s>]', doc, re.I)
    return m.start() if m else len(doc)


def foot_pos(doc: str) -> int:
    i = doc.lower().rfind('</body>')
    return i if i >= 0 else len(doc)


def unblock_fonts(doc: str) -> str:
    """Load Google Fonts stylesheets without blocking the first paint."""
    def fix(m: re.Match[str]) -> str:
        tag = m.group(0)
        if 'media=' in tag:
            return tag
        return tag[:-1].rstrip('/').rstrip() + ' media="print" onload="this.media=\'all\'">'
    return re.sub(r'<link\b[^>]*rel="stylesheet"[^>]*fonts\.googleapis\.com[^>]*>', fix, doc)


# ------------------------------------------------------------------ posts

CHROME_TEXT = {
    'zh': {'blog': '博客', 'all': '全部文章', 'home': 'GitHub 主页', 'newer': '← 较新的文章', 'older': '较早的文章 →',
           'published': '本文发表于 <a href="{up}">ZJU-OmniAI 博客</a> · {date} · 作者：{authors}',
           'cite': '转载或引用请注明出处：{url}', 'back': '← 返回博客首页', 'rss': 'RSS 订阅'},
    'en': {'blog': 'Blog', 'all': 'All posts', 'home': 'GitHub', 'newer': '← Newer', 'older': 'Older →',
           'published': 'Published on the <a href="{up}">ZJU-OmniAI Blog</a> · {date} · By {authors}',
           'cite': 'When sharing or citing, please link to {url}', 'back': '← Back to the blog', 'rss': 'RSS'},
}


def decorate(p: Post, site: dict[str, str], newer: Post | None, older: Post | None, lang: str = 'zh') -> None:
    """Add the shared head tags, lab bar and footer to one language version of a post."""
    path = BLOG / p['slug'] / ('en/index.html' if lang == 'en' else 'index.html')
    if not path.exists():
        raise SystemExit(f'Missing {path.relative_to(ROOT)} for post "{p["slug"]}"')
    T = CHROME_TEXT[lang]
    up = '../../' if lang == 'en' else '../'
    doc = path.read_text(encoding='utf-8')
    zh_url = site['url'] + p['slug'] + '/'
    url = zh_url + ('en/' if lang == 'en' else '')
    cover = site['url'] + p['cover'] if p.get('cover') else ''
    summary = field(p, 'summary', lang)
    head = [
        f'<link rel="icon" href="{up}favicon.svg" type="image/svg+xml">',
        f'<link rel="canonical" href="{esc(url)}">',
        f'<link rel="alternate" type="application/rss+xml" title="{esc(site["title"])}" href="{up}feed.xml">',
    ]
    if has_en(p):
        head += [f'<link rel="alternate" hreflang="zh-CN" href="{esc(zh_url)}">',
                 f'<link rel="alternate" hreflang="en" href="{esc(zh_url)}en/">']
    head += [
        f'<meta name="description" content="{esc(summary)}">',
        f'<meta name="author" content="{esc(authors_of(p, lang))}">',
        '<meta property="og:type" content="article">',
        f'<meta property="og:site_name" content="{esc(site["title"])}">',
        f'<meta property="og:title" content="{esc(full_title(p, lang))}">',
        f'<meta property="og:description" content="{esc(summary)}">',
        f'<meta property="og:url" content="{esc(url)}">',
        f'<meta property="article:published_time" content="{esc(p["date"])}">',
    ]
    if cover:
        head += [f'<meta property="og:image" content="{esc(cover)}">', '<meta name="twitter:card" content="summary_large_image">']
    head.append(f'<style>{CHROME_CSS.strip()}</style>')
    bar = (f'<div class="omni-bar" role="navigation" aria-label="ZJU-OmniAI {T["blog"]}"><div class="omni-bar-in">'
           f'<a class="omni-brand" href="{up}">{LOGO.format(cls="omni-logo", gid="omniLogoBar")}<span>ZJU-OmniAI</span><em>{T["blog"]}</em></a>'
           f'<span class="omni-links"><a href="{up}">{T["all"]}</a>'
           f'<a class="omni-hide" href="{esc(site["github"])}">{T["home"]}</a></span></div></div>')

    def link(q: Post) -> str:
        return f'{up}{esc(q["slug"])}/' + ('en/' if lang == 'en' and has_en(q) else '')

    pn = []
    if newer:
        pn.append(f'<a href="{link(newer)}"><small>{T["newer"]}</small>{esc(field(newer, "title", lang) if has_en(newer) else newer["title"])}</a>')
    if older:
        pn.append(f'<a class="omni-older" href="{link(older)}"><small>{T["older"]}</small>{esc(field(older, "title", lang) if has_en(older) else older["title"])}</a>')
    foot = ('<section class="omni-foot"><div class="omni-foot-in">'
            '<div>' + T['published'].format(up=up, date=esc(dotted(p['date'])), authors=esc(authors_of(p, lang))) + '</div>'
            f'<div class="omni-cite">{T["cite"].format(url=esc(url))}</div>'
            + (f'<div class="omni-pn">{"".join(pn)}</div>' if pn else '')
            + f'<div class="omni-nav"><a href="{up}">{T["back"]}</a>'
            f'<a href="{esc(site["github"])}">{T["home"]}</a><a href="{up}feed.xml">{T["rss"]}</a></div>'
            '</div></section>')
    doc = unblock_fonts(doc)
    doc = replace_block(doc, 'head', '\n'.join(head), head_pos(doc))
    doc = replace_block(doc, 'bar', bar, bar_pos(doc))
    doc = replace_block(doc, 'foot', foot, foot_pos(doc))
    path.write_text(doc, encoding='utf-8')


# ------------------------------------------------------------------ index page

INDEX_CSS = """
:root{--bg:#F8FBFF;--surface:#FFFFFF;--sunk:#EEF4FC;--line:#DCE6F3;--ink:#0B2447;--body:#38526F;--muted:#6A819F;
--brand:#0B6BE0;--brand-ink:#0549A0;--brand-soft:#E6F0FD;--hero0:#EAF2FD;
--sans:-apple-system,BlinkMacSystemFont,"PingFang SC","Hiragino Sans GB","Microsoft YaHei","Noto Sans SC",sans-serif;
--serif:"Source Serif 4","Songti SC","STSong","Noto Serif SC",Georgia,serif;color-scheme:light}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#0B1322;--surface:#111D31;--sunk:#14223A;--line:#24395C;
--ink:#EAF2FF;--body:#B7C7DD;--muted:#8398B6;--brand:#69C0FF;--brand-ink:#A3E3FF;--brand-soft:#16294A;--hero0:#10203A;color-scheme:dark}}
:root[data-theme="dark"]{--bg:#0B1322;--surface:#111D31;--sunk:#14223A;--line:#24395C;--ink:#EAF2FF;--body:#B7C7DD;--muted:#8398B6;
--brand:#69C0FF;--brand-ink:#A3E3FF;--brand-soft:#16294A;--hero0:#10203A;color-scheme:dark}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--body);font:16px/1.75 var(--sans);-webkit-font-smoothing:antialiased}
a{color:var(--brand);text-decoration:none}
.wrap{max-width:1080px;margin:0 auto;padding-left:max(16px,env(safe-area-inset-left,0px));padding-right:max(16px,env(safe-area-inset-right,0px))}
.top{position:sticky;top:0;z-index:5;background:color-mix(in srgb,var(--surface) 88%,transparent);backdrop-filter:saturate(1.4) blur(10px);-webkit-backdrop-filter:saturate(1.4) blur(10px);border-bottom:1px solid var(--line)}
.top .wrap{display:flex;align-items:center;gap:16px;min-height:56px}
.brand{display:inline-flex;align-items:center;gap:10px;color:var(--ink);font-weight:700;font-size:17px;margin-right:auto;white-space:nowrap}
.brand .logo{width:28px;height:28px}
.brand span{font-weight:500;color:var(--muted);font-size:15px;padding-left:10px;border-left:1px solid var(--line)}
.top nav{display:flex;gap:18px;font-size:14px;white-space:nowrap}
.top nav a{color:var(--body)}.top nav a:hover{color:var(--brand)}
@media (max-width:560px){.top nav .opt{display:none}}
.hero{background:radial-gradient(1200px 380px at 80% -40%,var(--hero0),transparent 70%),var(--bg);border-bottom:1px solid var(--line)}
.hero .wrap{padding-top:56px;padding-bottom:44px}
.eyebrow{margin:0 0 10px;font-size:13px;font-weight:700;letter-spacing:.14em;color:var(--brand)}
.hero h1{margin:0;color:var(--ink);font-size:clamp(32px,5vw,46px);line-height:1.15;letter-spacing:-.01em}
.lead{margin:14px 0 0;max-width:40em;font-size:clamp(16px,2vw,18px);color:var(--body)}
.loop{display:flex;flex-wrap:wrap;gap:8px;margin-top:20px;font-size:13px;font-weight:600}
.loop span{display:inline-flex;align-items:center;gap:6px;padding:3px 12px 3px 9px;border-radius:999px;background:var(--surface);border:1px solid var(--line);color:var(--ink)}
.loop i{width:9px;height:9px;border-radius:50%;display:inline-block}
.loop b{color:var(--muted);font-weight:400;align-self:center}
main{padding-top:36px;padding-bottom:64px}
.label{margin:0 0 14px;font-size:13px;font-weight:700;letter-spacing:.14em;color:var(--muted)}
.feature{display:grid;grid-template-columns:minmax(0,1.15fr) minmax(0,1fr);background:var(--surface);border:1px solid var(--line);border-radius:16px;overflow:hidden;color:inherit;transition:border-color .2s,box-shadow .2s,transform .2s}
.feature:hover{border-color:var(--brand);box-shadow:0 10px 30px -14px rgba(11,36,71,.35);transform:translateY(-1px)}
.feature .cover{background:var(--sunk);aspect-ratio:16/9;align-self:stretch}
.feature .cover img{display:block;width:100%;height:100%;object-fit:cover}
.feature .txt{padding:26px 28px;display:flex;flex-direction:column;gap:10px;min-width:0}
.meta{display:flex;flex-wrap:wrap;align-items:center;gap:6px 10px;font-size:13px;color:var(--muted)}
.type{display:inline-block;padding:1px 10px;border-radius:999px;background:var(--brand-soft);color:var(--brand-ink);font-weight:700;font-size:12.5px}
.tag{color:var(--muted)}.tag::before{content:"#"}
.feature h2{margin:4px 0 0;color:var(--ink);font-family:var(--serif);font-size:clamp(24px,3vw,30px);line-height:1.2}
.feature .sub{margin:0;color:var(--ink);font-size:16px;line-height:1.6}
.feature .sum{margin:0;color:var(--body);font-size:15px}
.feature .by{margin-top:auto;display:flex;justify-content:space-between;align-items:center;gap:12px;font-size:14px;color:var(--muted);padding-top:6px}
.feature .go{color:var(--brand);font-weight:700;white-space:nowrap}
@media (max-width:820px){.feature{grid-template-columns:1fr}.feature .txt{padding:20px}}
.archive{margin-top:48px}
.archive-head{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:10px;margin-bottom:6px}
.archive-head .label{margin:0}
.chips{display:flex;flex-wrap:wrap;gap:6px}
.chips button{font:600 13px var(--sans);color:var(--body);background:var(--surface);border:1px solid var(--line);border-radius:999px;padding:3px 12px;cursor:pointer}
.chips button[aria-pressed="true"]{background:var(--ink);border-color:var(--ink);color:var(--bg)}
.year{margin:22px 0 4px;font-size:14px;font-weight:700;color:var(--ink)}
.row{display:grid;grid-template-columns:64px minmax(0,1fr) auto;gap:16px;align-items:baseline;padding:14px 4px;border-top:1px solid var(--line);color:inherit}
.row:hover .t{color:var(--brand)}
.row .tags{display:flex;gap:6px;align-items:center}
.row .en{display:inline-block;padding:0 7px;border:1px solid var(--line);border-radius:999px;font-size:11.5px;font-weight:700;color:var(--muted);letter-spacing:.04em}
.row time{font-variant-numeric:tabular-nums;color:var(--muted);font-size:14px}
.row .t{display:block;color:var(--ink);font-weight:700;font-size:17px;line-height:1.45}
.row .s{display:block;color:var(--body);font-size:14.5px;line-height:1.6;margin-top:2px}
@media (max-width:560px){.row{grid-template-columns:1fr;gap:4px}.row .tags{justify-self:start}}
footer{border-top:1px solid var(--line);background:var(--surface);font-size:13.5px;color:var(--muted)}
footer .wrap{display:flex;flex-wrap:wrap;justify-content:space-between;gap:10px 24px;padding-top:24px;padding-bottom:32px}
footer nav{display:flex;flex-wrap:wrap;gap:6px 18px}
footer a{color:var(--body)}footer a:hover{color:var(--brand)}
:focus-visible{outline:2px solid var(--brand);outline-offset:2px;border-radius:4px}
@media (prefers-reduced-motion:reduce){.feature{transition:none}.feature:hover{transform:none}}
"""

FILTER_JS = """
(function(){var bs=document.querySelectorAll('.chips button'),rows=document.querySelectorAll('.row'),ys=document.querySelectorAll('.year');
bs.forEach(function(b){b.addEventListener('click',function(){var k=b.dataset.type;bs.forEach(function(x){x.setAttribute('aria-pressed',x===b)});
rows.forEach(function(r){r.hidden=!(k==='*'||r.dataset.type===k)});
ys.forEach(function(y){var any=false,n=y.nextElementSibling;while(n&&!n.classList.contains('year')){if(n.classList.contains('row')&&!n.hidden)any=true;n=n.nextElementSibling}y.hidden=!any})})})})();
"""


def index_page(site: dict[str, str], posts: list[Post]) -> str:
    feat = next((p for p in posts if p.get('featured')), posts[0])
    tags = ''.join(f'<span class="tag">{esc(t)}</span>' for t in feat.get('tags', []))
    cover = (f'<div class="cover"><img src="{esc(feat["cover"])}" alt="{esc(feat.get("cover_alt", feat["title"]))}" '
             'width="1280" height="720"></div>') if feat.get('cover') else ''
    feature = (f'<a class="feature" href="{esc(feat["slug"])}/">{cover}<div class="txt">'
               f'<div class="meta"><span class="type">{esc(feat["type"])}</span><time datetime="{esc(feat["date"])}">{esc(dotted(feat["date"]))}</time>{tags}</div>'
               f'<h2>{esc(feat["title"])}</h2>'
               + (f'<p class="sub">{esc(feat["subtitle"])}</p>' if feat.get('subtitle') else '')
               + f'<p class="sum">{esc(feat["summary"])}</p>'
               f'<div class="by"><span>{esc(authors_of(feat))}</span><span class="go">阅读全文 →</span></div></div></a>')
    types = list(dict.fromkeys(str(p['type']) for p in posts))
    chips = ''
    if len(types) > 1:
        chips = ('<div class="chips" role="group" aria-label="按类型筛选"><button type="button" data-type="*" aria-pressed="true">全部</button>'
                 + ''.join(f'<button type="button" data-type="{esc(t)}" aria-pressed="false">{esc(t)}</button>' for t in types) + '</div>')
    rows: list[str] = []
    year = ''
    for p in posts:
        if p['date'][:4] != year:
            year = p['date'][:4]
            rows.append(f'<div class="year">{year}</div>')
        rows.append(f'<a class="row" href="{esc(p["slug"])}/" data-type="{esc(p["type"])}">'
                    f'<time datetime="{esc(p["date"])}">{esc(p["date"][5:].replace("-", "."))}</time>'
                    f'<span><span class="t">{esc(p["title"])}</span>'
                    + (f'<span class="s">{esc(p["subtitle"])}</span>' if p.get('subtitle') else '')
                    + '</span><span class="tags">' + ('<span class="en" title="另有英文版 · English version available">EN</span>' if has_en(p) else '')
                    + f'<span class="type">{esc(p["type"])}</span></span></a>')
    loop = ''.join(f'<span><i style="background:{c}"></i>{n}</span>' + ('<b>→</b>' if k < 3 else '')
                   for k, (n, c) in enumerate((('感知', '#0B8A9A'), ('推理', '#1E5FD0'), ('行动', '#1C8754'), ('记忆', '#5B4CC4'))))
    year_now = datetime.now(CST).year
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>{esc(site['title_zh'])} · ZJU-OmniAI</title>
<meta name="description" content="{esc(site['description'])}">
<link rel="icon" href="favicon.svg" type="image/svg+xml">
<link rel="canonical" href="{esc(site['url'])}">
<link rel="alternate" type="application/rss+xml" title="{esc(site['title'])}" href="feed.xml">
<meta property="og:type" content="website">
<meta property="og:title" content="{esc(site['title_zh'])} · ZJU-OmniAI">
<meta property="og:description" content="{esc(site['description'])}">
<meta property="og:url" content="{esc(site['url'])}">
{f'<meta property="og:image" content="{esc(site["url"] + feat["cover"])}">' if feat.get('cover') else ''}
<style>{INDEX_CSS.strip()}</style>
</head>
<body>
<header class="top"><div class="wrap">
<a class="brand" href="./">{LOGO.format(cls='logo', gid='omniLogoTop')}ZJU-OmniAI<span>Blog · 博客</span></a>
<nav><a href="{esc(site['github'])}">GitHub 主页</a><a class="opt" href="{esc(site['huggingface'])}">Hugging Face</a><a class="opt" href="feed.xml">RSS</a></nav>
</div></header>
<section class="hero"><div class="wrap">
<p class="eyebrow">ZJU-OMNIAI · 浙江大学</p>
<h1>{esc(site['title_zh'])}</h1>
<p class="lead">技术报告、模型评测与研究笔记。从数字世界到物理世界，记录我们在具身智能、空间智能与智能体上的实践。</p>
<div class="loop" aria-label="感知、推理、行动、记忆">{loop}</div>
</div></section>
<main class="wrap">
<p class="label">最新文章</p>
{feature}
<section class="archive" aria-labelledby="all">
<div class="archive-head"><p class="label" id="all">全部文章 · {len(posts)} 篇</p>{chips}</div>
{''.join(rows)}
</section>
</main>
<footer><div class="wrap">
<span>© {year_now} ZJU-OmniAI · 浙江大学 · 文章版权归作者所有，转载请注明出处</span>
<nav><a href="{esc(site['github'])}">GitHub 主页</a><a href="{esc(site['huggingface'])}">Hugging Face</a><a href="{esc(site['xiaohongshu'])}">小红书</a><a href="feed.xml">RSS</a></nav>
</div></footer>
{f'<script>{FILTER_JS.strip()}</script>' if chips else ''}
</body>
</html>
"""


# ------------------------------------------------------------------ feed

def feed(site: dict[str, str], posts: list[Post]) -> str:
    items = []
    for p in posts:
        url = site['url'] + p['slug'] + '/'
        when = datetime.strptime(p['date'], '%Y-%m-%d').replace(hour=9, tzinfo=CST)
        items.append(f'<item><title>{esc(full_title(p))}</title><link>{esc(url)}</link><guid>{esc(url)}</guid>'
                     f'<pubDate>{format_datetime(when)}</pubDate><category>{esc(p["type"])}</category>'
                     f'<dc:creator>{esc(authors_of(p))}</dc:creator><description>{esc(p["summary"])}</description></item>')
    built = format_datetime(datetime.strptime(posts[0]['date'], '%Y-%m-%d').replace(hour=9, tzinfo=CST))
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:atom="http://www.w3.org/2005/Atom"><channel>'
            f'<title>{esc(site["title"])}</title><link>{esc(site["url"])}</link><description>{esc(site["description"])}</description>'
            f'<language>zh-CN</language><lastBuildDate>{built}</lastBuildDate>'
            f'<atom:link href="{esc(site["url"])}feed.xml" rel="self" type="application/rss+xml"/>'
            + ''.join(items) + '</channel></rss>\n')


def favicon() -> str:
    return LOGO.format(cls='f', gid='g').replace('<svg class="f" ', '<svg xmlns="http://www.w3.org/2000/svg" ').replace(' aria-hidden="true"', '') + '\n'


# ------------------------------------------------------------------ main

REQUIRED = ('slug', 'date', 'type', 'title', 'summary')


def main() -> None:
    data = json.loads(DATA.read_text(encoding='utf-8'))
    site: dict[str, str] = data['site']
    posts: list[Post] = data['posts']
    for p in posts:
        missing = [k for k in REQUIRED if not p.get(k)]
        if missing:
            raise SystemExit(f'Post {p.get("slug", "?")} is missing {", ".join(missing)} in posts.json')
        datetime.strptime(p['date'], '%Y-%m-%d')
        if p.get('cover') and not (BLOG / p['cover']).exists():
            raise SystemExit(f'Cover not found: blog/{p["cover"]}')
    slugs = [p['slug'] for p in posts]
    if len(set(slugs)) != len(slugs):
        raise SystemExit('Duplicate slug in posts.json')
    posts.sort(key=lambda p: p['date'], reverse=True)
    for i, p in enumerate(posts):
        newer, older = posts[i - 1] if i > 0 else None, posts[i + 1] if i + 1 < len(posts) else None
        decorate(p, site, newer, older)
        if has_en(p):
            decorate(p, site, newer, older, 'en')
    (BLOG / 'index.html').write_text(index_page(site, posts), encoding='utf-8')
    (BLOG / 'feed.xml').write_text(feed(site, posts), encoding='utf-8')
    (BLOG / 'favicon.svg').write_text(favicon(), encoding='utf-8')
    print(f'Built {len(posts)} post(s): ' + ', '.join(slugs), file=sys.stderr)


if __name__ == '__main__':
    main()
