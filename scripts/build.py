"""读取 config.yml，从 google/fonts 取字体，生成 assets/ 下的全部 SVG，并更新 README 的作品区。

用法：python scripts/build.py
  - 设了 GITHUB_TOKEN（Actions 里自动有）时，「墨痕」「开源」「语言」用真实数据；否则用示意数据。
  - BUILD_DATE=2026-02-04 可指定日期（默认北京时间今天），用于预览落款。
  - --pin：只刷新 README 里的素材地址（指到每个文件最后一次改动所在的提交），不重画素材；
    提交新素材之后要再跑一次它，新内容才算「有了自己的提交」。
"""
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

try:
    import yaml
    import fontTools  # noqa: F401
except ModuleNotFoundError as e:
    sys.exit(f"缺少依赖 {e.name}。当前用的 Python 是：{sys.executable}\n"
             f"请运行：\"{sys.executable}\" -m pip install -r scripts/requirements.txt")

import almanac
import banner
import ink
import inktrace
import languages
import opensource
import sections
from glyphs import Font

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
GOOGLE_FONTS = "https://raw.githubusercontent.com/google/fonts/main/"


def fetch_font(rel, font_dir):
    path = font_dir / Path(rel).name
    if not path.exists():
        print(f"下载字体 {rel}")
        font_dir.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".part")
        with urllib.request.urlopen(GOOGLE_FONTS + urllib.parse.quote(rel), timeout=180) as r, open(tmp, "wb") as f:
            f.write(r.read())
        tmp.replace(path)
    return str(path)


def today():
    if os.environ.get("BUILD_DATE"):
        return date.fromisoformat(os.environ["BUILD_DATE"])
    return datetime.now(timezone(timedelta(hours=8))).date()


written = set()
ASSET_BASE = ""  # config.yml 的 assets_base；空串 = README 里用仓库相对路径
_sha_cache = {}


def last_commit(name):
    """素材文件最后一次改动的提交（短 sha）。新画还没提交的素材没有，返回空串。"""
    if name not in _sha_cache:
        out = subprocess.run(["git", "log", "-1", "--format=%h", "--", f"assets/{name}"],
                             cwd=ROOT, capture_output=True, text=True)
        _sha_cache[name] = out.stdout.strip() if out.returncode == 0 else ""
    return _sha_cache[name]


def asset_url(name):
    """素材在 README 里的地址。

    配了 assets_base 时用 jsDelivr，并固定到该文件最后一次改动的提交（@<sha>）：
    地址随内容变、又是永久缓存（jsDelivr 对分支 @main 的解析要缓存半天，清缓存也刷不动，
    2026-12-25 实测），camo 与 jsDelivr 都不用等过期。新素材还没提交时先挂 main 凑合。
    """
    if not ASSET_BASE:
        return f"assets/{name}"
    return f"{ASSET_BASE}@{last_commit(name) or 'main'}/assets/{name}"


def write(name, text):
    out = ASSETS / name
    out.parent.mkdir(parents=True, exist_ok=True)
    old = out.read_text(encoding="utf-8") if out.exists() else None
    if old != text:
        out.write_text(text, encoding="utf-8", newline="\n")
    written.add(name)
    print(f"{'更新' if old != text else '未变'} assets/{name}  ({len(text.encode()) / 1024:.0f} KB)")


def write_themed(stem, make):
    """铺纸的组件出两版：assets/<stem>-light.svg 浅纸、-dark.svg 「言」的暗纸，README 按主题二选一（见 themed）。"""
    for theme, palette in (("light", ink.LIGHT), ("dark", ink.DARK)):
        ink.use(palette)
        write(f"{stem}-{theme}.svg", make())
    ink.use(ink.LIGHT)


def keep_themed(stem):
    """取数失败：两版都保留上一次的，不拿示意数据覆盖，也别被当成旧文件清掉。"""
    written.update({f"{stem}-light.svg", f"{stem}-dark.svg"})


def themed(stem, alt, width="100%", href=None):
    """浅 / 深两张图，按 GitHub 自己的主题设置二选一。

    不用 <picture>：它跟的是系统的 prefers-color-scheme，GitHub 设成浅色而系统是深色时会显示深色版。
    GitHub 的样式表按 <a> 的 href 末尾的 #gh-light-mode-only / #gh-dark-mode-only 隐藏另一张
    （选择器只认 href，不认 src）。素材走外链（assets_base）时图会被改写成 camo 代理地址，
    src 上的记号进了代理路径就不再是末尾，所以一律用 <a> 包起来：有链接的用项目地址挂记号，
    没有的把记号挂在素材自己的地址上。
    """
    out = []
    for theme in ("light", "dark"):
        mark = f"#gh-{theme}-mode-only"
        src = asset_url(f"{stem}-{theme}.svg")
        img = f'<img src="{src}" width="{width}" alt="{alt}">'
        link = f"{href}{mark}" if href else f"{src}{mark}"
        out.append(f'<a href="{link}">{img}</a>')
    return "".join(out)


def works_block(works, has_empty, empty_alt):
    cards = [themed(f'card-{p["id"]}', p["name"], "49%", p.get("url")) for p in works]
    if has_empty:
        cards.append(themed("card-empty", empty_alt, "49%"))
    # 每行两张写在同一行里，免得换行符在两张卡片之间多出空白
    return "\n".join(" ".join(cards[i:i + 2]) for i in range(0, len(cards), 2))


def update_readme(block):
    readme = ROOT / "README.md"
    text = readme.read_text(encoding="utf-8")
    new, n = re.subn(r"(<!-- works:start -->\n).*?(<!-- works:end -->)",
                     lambda m: m.group(1) + block + "\n" + m.group(2), text, flags=re.S)
    if n == 0:
        print("README.md 里没找到 <!-- works:start --> / <!-- works:end -->，跳过作品区")
    elif new != text:
        readme.write_text(new, encoding="utf-8", newline="\n")
        print("更新 README.md 作品区")


def refresh_asset_urls():
    """README 里的素材地址统一刷成当次的地址（jsDelivr + 该文件最后一次改动的提交）。

    相对路径、旧地址、带 ?v= 的地址都认；片段（#gh-*-mode-only）原样留着。
    """
    readme = ROOT / "README.md"
    text = readme.read_text(encoding="utf-8")
    pat = re.compile(r"(?:https?://[^\"'\s<>]+?/)?assets/(?P<name>[\w.-]+\.svg)"
                     r"(?:\?v=[0-9a-f]+)?(?P<frag>#[^\"'\s>]*)?")

    def repl(m):
        name = m.group("name")
        if not (ASSETS / name).exists():
            return m.group(0)
        return asset_url(name) + (m.group("frag") or "")

    new = pat.sub(repl, text)
    if new != text:
        readme.write_text(new, encoding="utf-8", newline="\n")
        print("更新 README.md 素材地址")


def main():
    global ASSET_BASE
    cfg = yaml.safe_load((ROOT / "config.yml").read_text(encoding="utf-8"))
    ASSET_BASE = str(cfg.get("assets_base") or "").rstrip("/")
    font_dir = ROOT / cfg["fonts"].get("dir", "fonts")
    serif_path = fetch_font(cfg["fonts"]["serif"], font_dir)
    fonts = {
        "serif": Font(serif_path, 400),
        "serif_medium": Font(serif_path, 500),
        "serif_semibold": Font(serif_path, 600),
        "serif_bold": Font(serif_path, 700),
        "brush": Font(fetch_font(cfg["fonts"]["brush"], font_dir)),
    }
    seed = cfg.get("seed", 7)
    day = today()

    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    login = cfg["profile"]["login"]
    # 「自己的」仓库：用户名 + 自己名下的组织（项目搬进组织后仍算自己的）
    owners = [login] + [str(o) for o in cfg["profile"].get("orgs") or []]

    b = cfg["banner"]
    colophon = b.get("colophon", "").format(**almanac.fields(day))
    write_themed("banner", lambda: banner.build(b, fonts, colophon, seed, almanac.season(day)))

    for sid, s in cfg["sections"].items():
        for theme in ("light", "dark"):
            write(f"title-{sid}-{theme}.svg", sections.title(fonts, s["title"], s.get("note", ""), theme))
    for theme in ("light", "dark"):
        write(f"intro-{theme}.svg", sections.intro(fonts, cfg["intro"], theme))

    works = cfg.get("works") or []
    for i, p in enumerate(works):
        write_themed(f"card-{p['id']}", lambda: sections.card(fonts, p, i, seed))
    has_empty = len(works) % 2 == 1
    if has_empty:
        write_themed("card-empty", lambda: sections.empty_card(fonts, cfg["empty_card"], seed))
    update_readme(works_block(works, has_empty, cfg["empty_card"]["title"]))

    days = None
    if token:
        try:
            days = inktrace.fetch(login, token)
        except Exception as e:  # 网络或权限问题：保留上一次的墨痕
            print(f"取提交记录失败，保留现有 assets/ink-*.svg：{e}")
            keep_themed("ink")
    else:
        print("未设置 GITHUB_TOKEN：墨痕、开源、语言使用示意数据（Actions 里会自动用真实记录）")
        days = inktrace.mock(day, seed)
    if days:
        it = cfg.get("inktrace", {})
        write_themed("ink", lambda: inktrace.build(fonts, days, seed, it.get("highlight", 2), it.get("labels", "en")))

    prs, own = None, None
    if token:
        try:
            since = day - timedelta(days=365)
            prs = opensource.fetch(login, token, since, owners)
            own = opensource.own(login, token, since, owners)
        except Exception as e:
            print(f"取 PR 记录失败，保留现有 assets/opensource-*.svg、merged-*.svg：{e}")
            prs = own = None
            keep_themed("opensource")
            keep_themed("merged")
    else:
        prs = opensource.mock()
        own = opensource.mock_own()
    if prs is not None:
        oc = cfg.get("opensource", {})
        write_themed("opensource", lambda: opensource.build(fonts, prs, own, oc.get("rows", 6)))
        write_themed("merged", lambda: opensource.trail(fonts, prs, oc.get("recent", 4)))

    langs = None
    if token:
        try:
            langs = languages.fetch(login, token, owners)
        except Exception as e:
            print(f"取仓库语言失败，保留现有 assets/languages-*.svg：{e}")
            keep_themed("languages")
    else:
        langs = languages.mock()
    if langs:
        write_themed("languages", lambda: languages.build(fonts, langs, cfg.get("languages", {}).get("rows", 6)))

    # 全部素材齐了再改 README：手写的那些素材地址刷成 jsDelivr 固定提交的地址
    refresh_asset_urls()

    # 清理不再生成的素材（比如从 config 里删掉的作品、改成明暗两版之前的旧文件）
    for old in ASSETS.glob("*.svg"):
        if old.name not in written:
            old.unlink()
            print(f"删除 assets/{old.name}")


if __name__ == "__main__":
    if "--pin" in sys.argv:
        # 只刷 README 的素材地址：素材提交之后跑，新内容才查得到自己所在的提交
        ASSET_BASE = str(yaml.safe_load((ROOT / "config.yml").read_text(encoding="utf-8")).get("assets_base") or "").rstrip("/")
        refresh_asset_urls()
        sys.exit(0)
    sys.exit(main())
