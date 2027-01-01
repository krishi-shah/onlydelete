# What `onlydelete clean` deletes in real projects

We ran `clean` on real projects and read every deletion, or let a compiler judge it. All runs used the files of one commit, without the history.

## Projects that it had never seen

The rules were finished before these four were tried. All four were run with `--app`.

| Project | Commit | Deleted | Lines | Wrong |
| --- | --- | --- | --- | --- |
| usememos/memos | 2f20b8d | 34 | 374 | 0 |
| juice-shop/juice-shop | 2ce4a9b | 10 | 348 | 0 |
| sissbruecker/linkding | 33a9c58 | 2 | 9 | 0 |
| paperless-ngx/paperless-ngx | 422f02a | 1 | 13 | 0 |

After the cleanup of memos, `tsc` accepts its web app, and `go vet` accepts the changed Go packages and the API server that uses them.

For each deletion we searched the whole project for the name. Wrong means that something in the project still uses it. Use from outside the project cannot be seen this way. Four projects are a small sample, so this is not an accuracy figure.

## Projects that shaped the rules

These were used to find and fix mistakes, so they say little about other projects.

| Project | Commit | Option | Deleted | Lines |
| --- | --- | --- | --- | --- |
| gohugoio/hugo | 76208f2 | `--app` | 65 | 732 |
| lnbits | 6c6e686 | `--app` | 10 | 69 |
| redash | ddcd450 | `--app` | 7 | 28 |
| square/okhttp | d5e2c18 | | 4 | 4 |
| louislam/uptime-kuma | f890e89 | | 3 | 45 |
| nikola | 3cb2208 | `--app` | 2 | 45 |
| healthchecks | 5be3570 | `--app` | 2 | 8 |
| excalidraw/excalidraw | 65d0ecd | | 2 | 8 |
| BurntSushi/ripgrep | 496a9db | | 2 | 8 |
| mycli | 36ae732 | `--app` | 0 | 0 |
| spotdl | 58ced9a | `--app` | 0 | 0 |
| redis/redis | 2c5cf6d | | 0 | 0 |

After the cleanup of Hugo, `go vet ./...` still accepts all of its packages, including the tests.

In Nikola, one of the two functions is documented for people who write plugins. That project is a library, so `--app` is the wrong option for it. Without the option the function stays.

## Mistakes that we found and fixed

Each of these is now a test.

| Project | What went wrong |
| --- | --- |
| healthchecks | Django calls the methods of a class that was handed to it |
| Nikola | Plugins are loaded by file name, and an import of the standard library looked like a use of one |
| Nikola | Markdown looks for a function named `makeExtension` |
| Nikola, LNbits | A page calls a function of a script, but a bundled library made the script look like a module |
| LNbits | Functions marked as deprecated are kept for other projects |
| Hugo | The build tool Mage runs exported functions by name |

## What this shows

* Well kept projects have little unused code that can be found this way. Three of the sixteen had none.
* The mistakes came from code that is called without its name being written down. There will be more ways to do that than we know. So run your tests after a cleanup, and please report what it got wrong.
