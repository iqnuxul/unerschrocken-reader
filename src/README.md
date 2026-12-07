# 图书馆源文件

```
src/
├── site.py          生成器：书架、目录页、章节精读页
├── template.html    精读页模板（句子数据已清空）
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
  "password_secret": "BOOK_PASSWORD",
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
- `password_secret` 是密码的 Secret 名。在仓库 **Settings → Secrets and variables → Actions** 里添加同名 Secret。
  现有：`MONEY_PASSWORD`（小狗钱钱）；其他书默认用 `BOOK_PASSWORD`。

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
```
