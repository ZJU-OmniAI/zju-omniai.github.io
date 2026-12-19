# zju-omniai.github.io

GitHub Pages for the ZJU-OmniAI organization, served from `main` at <https://zju-omniai.github.io/>. The lab homepage itself is the GitHub organization profile (<https://github.com/ZJU-OmniAI>, maintained in `ZJU-OmniAI/.github`); this repository holds only the blog and URL redirects.

- `/` redirects to the GitHub organization homepage.
- `/blog/` is the lab blog (see below).
- `/EmbodiedMemoryBench/` redirects to `https://zju-omniai.github.io/Embodied-Omni/EmbodiedMemoryBench/`, keeping query parameters and section anchors. The project website and code stay in [Embodied-Omni](https://github.com/ZJU-OmniAI/Embodied-Omni). Never remove this folder: the old URL is printed in published material.

Project repositories with their own Pages (for example `Embodied-Omni`, `vla-corrector`, `VLA-Delta`) are served at `https://zju-omniai.github.io/<repo>/` by those repositories. Do not create a top-level folder here with the same name as a repository.

## Blog · 博客

```
blog/
  posts.json          the list of posts (the only file to edit besides the posts)
  covers/<slug>.jpg   16:9 cover, 1280×720 JPEG
  <slug>/index.html   the post: a complete self-contained HTML page
  <slug>/...          its own videos, posters, images (relative paths)
  index.html, feed.xml, favicon.svg   generated, do not edit
tools/build_blog.py   builds the above
tools/sync_github_posts.py   generates posts kept in other repositories (see below)
blog/vendor/          KaTeX 0.16.11 and Mermaid 11.4.1 (MIT), self-hosted for those posts
```

### Posts written in other repositories

Some surveys are written directly in a GitHub repository (for example the Chinese README of `Awesome-Closed-Loop-VLA`, `Awesome-World-Model`, `Awesome-Jev`). The repository stays where they are written and maintained; the blog shows a copy. Such a post has a `source` in `posts.json`:

```json
"source": {"repo": "ZJU-OmniAI/Awesome-Closed-Loop-VLA", "file": "README_zh.md", "en": "README.md"}
```

(`en` is the English version of the same text, published at `blog/<slug>/en/` with a 中文 / English switch on both pages; its header uses `title_en`, `subtitle_en` and `summary_en` from `posts.json`. `ref` defaults to the default branch.) Do not edit `blog/<slug>/` of these posts by hand: `python3 tools/sync_github_posts.py [SLUG ...]` renders the file with GitHub's own Markdown renderer, copies its images into `blog/<slug>/assets/` (wide images scaled to 1600 px, so the post loads from github.io only, which also works in mainland China), points other relative links to the files on GitHub, writes the page (math by KaTeX and diagrams by Mermaid, both served from `blog/vendor/`), and runs `tools/build_blog.py`. The first `# Title` line and the language switch line are dropped; the header shows `title` and `subtitle` from `posts.json`. Set `GITHUB_TOKEN` to avoid the anonymous API rate limit.

The workflow `.github/workflows/sync-blog.yml` runs the same script every day at 10:17 Beijing time (and on demand from the Actions tab) and publishes any change, so edits to those repositories reach the blog within a day. To add another one: make a 1280×720 cover, add the entry with `source` to `posts.json`, and run the script.

### Adding a post

1. Put the finished page in `blog/<slug>/index.html` with everything it loads next to it (`videos/`, `posters/`, `images/` …, referenced by relative paths). The slug is short, lowercase, with hyphens, and becomes the URL: `https://zju-omniai.github.io/blog/<slug>/`. Copy only files the page uses.
2. Add a 1280×720 cover at `blog/covers/<slug>.jpg`, made from the group's own footage or figures.
3. Add an entry to `posts` in `blog/posts.json`:

   | field | meaning |
   |---|---|
   | `slug` | folder name |
   | `date` | publication date, `YYYY-MM-DD` |
   | `type` | one of 技术报告 · 模型评测 · 研究笔记 · 论文解读 · 教程 · 随笔 (the blog list filters by it) |
   | `tags` | a few keywords |
   | `title`, `subtitle` | as on the post |
   | `summary` | one or two plain sentences for the list, the share card and RSS |
   | `authors` | names as they should appear |
   | `cover`, `cover_alt` | `covers/<slug>.jpg` and a description of it |
   | `featured` | optional, `true` pins the post as the large card instead of the newest |
   | `title_en`, `subtitle_en`, `summary_en` | optional, for posts that also have an English page (`blog/<slug>/en/index.html`); such posts get a 中文 / English switch, English lab bar and footer, and an EN mark in the post list |

4. Run `python3 tools/build_blog.py`. It rebuilds `blog/index.html` and `blog/feed.xml` and adds to each post, between `omni-blog` comment markers, the shared head tags (favicon, share card), the lab bar at the top, and the footer (date, authors, citation URL, newer/older links). It also makes Google Fonts load without blocking the page, since they are slow or blocked in mainland China. It never changes the post's own content, and running it again gives the same result.
5. Commit and push to `main`; Pages publishes in about a minute. Then rebuild the Blog section of the organization homepage in `ZJU-OmniAI/.github` (`tools/build_blog.py` there, see its README).

Keep each file under 100 MB (GitHub's limit) and a post's videos compressed (H.264 MP4, `preload="none"`); the site as a whole should stay well under 1 GB.
