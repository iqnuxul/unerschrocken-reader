# 图书馆源文件

## 🚀 最省事：上传整本书，全自动

1. 在 GitHub 网页上打开仓库的 `uploads/` 文件夹 → **Add file → Upload files**，把整本书拖进去 → **Commit changes**。
   - 格式：`.epub`（最好）、`.pdf`（要能复制文字，扫描版不行）、`.txt`；德语、法语都可以。
   - 文件名就是这本书的代号（网页文件名用它），用英文或拼音，不要空格，如 `etranger.epub`。
2. GitHub Actions「自动精读笔记」会自动：
   识别书名、作者、语言 → 找出章节（跳过封面、版权页、目录等，前言后记单独标出）→ 逐页写精读笔记 →
   每写完一章就加密发布，书架和目录页自动更新。
3. 在仓库的 **Actions** 页面能看进度；运行摘要里会写出识别到的章节和这本书的**密码**。
   一本书太长、5 小时跑不完时，会自动接着跑。

写完后可以再改 `src/books/<代号>/book.json`（中文书名、月份、简介、颜色……），推送后页面自动更新。

**只需要设置一次**（用你的 Claude 会员，不用另外付费）：
1. 在自己电脑的终端里运行 `claude setup-token`（需要先装 Claude Code），浏览器里确认后会打印一串令牌，复制下来（有效期一年）。
2. 仓库 **Settings → Secrets and variables → Actions → New repository secret**，名字 `CLAUDE_CODE_OAUTH_TOKEN`，值粘贴刚才的令牌。

用会员额度跑：一本书要调用很多次，可能会碰到会员的用量上限，这时会自动暂停、等额度恢复后接着写（也会占用你平时用 Claude 的额度）。
不想占会员额度的话，也可以改用按量付费的 API 密钥：添加 Secret `ANTHROPIC_API_KEY`（console.anthropic.com 申请），并删掉 `CLAUDE_CODE_OAUTH_TOKEN`。

## 🔑 密码

每本书的页面密码**自动生成 = 书名每个词的首字母 + 年月（YYMM）**，不用设置任何东西：

| 书 | month | 密码 |
|---|---|---|
| Le Petit Prince | 2026-12 | `lpp2612` |
| Ente, Tod und Tulpe | 2026-12 | `etut2612` |
| Momo（只有一个词时取前 4 个字母） | 2028-09 | `momo2809` |

- 查所有书的密码：`python3 src/site.py passwords`
- 想给某本书指定密码：在它的 `book.json` 里加 `"password": "你想要的密码"`。
- 想用不公开的密码：在 `book.json` 里写 `"password_secret": "XXX_PASSWORD"`，再到仓库 Secrets 里添加同名 Secret（小狗钱钱就是这样，用 `MONEY_PASSWORD`）。
- 改了密码（或改了 month / 书名）后，在 Actions 里手动运行一次「发布图书馆」，重新加密所有页面。
- 注意：仓库是公开的，规则写在这里，知道规则的人能猜出密码；章节数据文件本身也在仓库里公开。密码只是挡一下网页。

---

以下是手动加章节、手动建书的说明（全自动流程生成的也是同样的文件）。

```
src/
├── site.py          生成器：书架、目录页、章节精读页
├── template.html    精读页模板（句子数据已清空）
├── autonotes.py     全自动：拆书、识别章节、调用 Claude 写精读笔记
└── books/
    └── <书的文件夹>/
        ├── book.json             书的信息
        └── kapitel1.js …         各章数据（也可命名为 money_ch1_data.js）
```

推到 `main` 后，GitHub Actions（「发布图书馆」）会自动：
生成并加密改动过的章节 → 在目录页点亮章节 → 更新书架首页 → 提交。

## 加一章

把数据文件放进对应书的文件夹，文件名 `kapitel5.js` 或 `money_ch5_data.js`（数字是章节号），推送即可。

后记、序言这类不算章节的部分，也按顺序编个号（如 `money_ch19_data.js`），再在 `book.json` 对应条目里加 `"label": "后记"`，目录和页面上就会显示「后记」而不是数字。

数据格式：

```js
// Ein Hund namens Money — Kapitel 5: Moneys früherer Besitzer (S. 63–72)
const PAGE_TITLES = { 63: "这一页的中文小标题", ... };
const data = [
[页码, "德语原句", "中文翻译", [["词条", "释义"], ...], "<b>语法点</b>：讲解"],
...
];
```

## 加一本书

新建文件夹 `src/books/<英文短名>/`，放 `book.json`：

```json
{
  "month": "2027-03",
  "zh": "毛毛",
  "title": "Momo",
  "author": "Michael Ende",
  "tag": "奇幻小说",
  "note": "书架卡片上的一句话简介",
  "color": "#c26a1b",
  "book_cover": "img/momo.jpg",
  "cover": "img/momo-avatar.png",
  "prefix": "momo",
  "speak_word": "Momo",
  "chapters": [
    {"de": "Kapitel 1 德语标题", "zh": "中文标题", "page": 7}
  ]
}
```

- `month` 决定书架上的年份和月份。
- `book_cover` 是书的封面照片，显示在书架和目录页；`cover` 是精读页标题旁的小插画（线稿效果最好，深色模式会反色）。
  书架和目录页优先用 `book_cover`，没有就用 `cover`；两个都没有，会自动用 `color` 做纯色封面。
- `prefix` 决定页面文件名：目录 `momo-index.html`，章节 `momo1.html`、`momo2.html`…
- `chapters` 可以先写空列表 `[]`，有数据的章节会自动出现在目录里。
- 密码见上面「🔑 密码」，默认自动生成。

## 法语书

和德语书走同一套流程，只有三点不同：

1. `book.json` 里加 `"lang": "fr"`（书架上就会放进「法语区」）。
2. 章节文件名用 `chapitre5.js`（也可以继续用 `xxx_ch5_data.js`），第一行注释写
   `// Le Petit Prince — Chapitre 5: 法语标题 (p. 21–24)`。
3. 数据格式一样，只是第二项写法语原句：

```js
[11, "J'ai ainsi vécu seul, sans personne avec qui parler véritablement.",
 "我就这样孤独地生活着，没有一个可以真正说得上话的人。",
 [["vivre (vécu)", "生活"], ["parler avec qn", "和某人说话"]],
 "<b>复合过去时</b>：j'ai vécu。"],
```

生成的精读页会自动换成：法语语音朗读（fr-FR）、「搜索法语或中文」、页脚「法语版」；
词条里的 `qn` / `qch` 点击时读作 quelqu'un / quelque chose。`book.json` 的 `chapters` 里标题可以写 `"fr"` 也可以写 `"de"`。

## 本地运行

```bash
python3 src/site.py pages                                   # 只更新书架和目录页
MONEY_PASSWORD=... python3 src/site.py build src/books/money/kapitel3.js
python3 src/autonotes.py run         # 本地跑全自动（处理 uploads/ 里的书；本机 claude 已登录时设 CLAUDE_CODE_OAUTH_TOKEN 或 ANTHROPIC_API_KEY）
```
