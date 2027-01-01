# What `onlydelete clean` deletes in real projects

We ran `clean` on real projects and read every deletion, or let a compiler judge it. All runs used the files of one commit, without the history.

## Projects that it had never seen

The rules were finished before these projects were tried. All of them were run with `--app`.

| Project | Commit | Deleted | Lines | Wrong |
| --- | --- | --- | --- | --- |
| usememos/memos | 2f20b8d | 34 | 374 | 0 |
| juice-shop/juice-shop | 2ce4a9b | 10 | 348 | 0 |
| sissbruecker/linkding | 33a9c58 | 2 | 9 | 0 |
| paperless-ngx/paperless-ngx | 422f02a | 1 | 13 | 0 |
| BookStackApp/BookStack | 173fd86 | 35 | 273 | 0 |
| umami-software/umami | 71b7be5 | 33 | 152 | 0 |
| mealie-recipes/mealie | 0d778ac | 26 | 302 | 0 |
| mihonapp/mihon | 4656894 | 13 | 13 | 0 |
| atuinsh/atuin | 010560d | 9 | 34 | 0 |
| ShareX/ShareX | f37106a | 4 | 20 | 0 |
| TeamNewPipe/NewPipe | e016c27 | 3 | 6 | 0 |
| lobsters/lobsters | 063b69d | 1 | 10 | 0 |
| koel/koel | f832b95 | 1 | 1 | 0 |
| pocketbase/pocketbase | 7f2773e | 1 | 1 | 0 |
| gotify/server | 7a747e8 | 0 | 0 | 0 |
| pi-hole/pi-hole | f961c0b | 0 | 0 | 0 |
| httpie/cli | 5b604c3 | 17 | 166 | 0 |
| Flexget/Flexget | 69df072 | 15 | 132 | 0 |
| pretix/pretix | 8dcb625 | 7 | 98 | 0 |
| beetbox/beets | 675c129 | 2 | 16 | 0 |
| sabnzbd/sabnzbd | b3b65b9 | 1 | 5 | 0 |
| zulip/zulip-terminal | 262087d | 1 | 9 | 0 |
| maxtepkeev/architect | 75c18ac | 0 | 0 | 0 |

After the cleanup of memos, `tsc` accepts its web app, and `go vet` accepts the changed Go packages and the API server that uses them. The other projects were not compiled. In the last seven, which are Python projects, Ruff finds no new undefined name after the cleanup.

Python constants are new in version 0.7.0. Only the last seven projects were tried with them.

For each deletion we searched the whole project for the name. Wrong means that something in the project still uses it. Use from outside the project cannot be seen this way. Twenty three projects are a small sample, so this is not an accuracy figure.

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
| Nikola | Only the last line of a comment was read, so the words "for compatibility" above it were missed |

## How long it takes

Times on one Windows laptop. Before means version 0.6.0. Every deletion in 35 projects stayed the same.

| Step | Project | Before | Now |
| --- | --- | --- | --- |
| Read 2,622 files for the first time, two runs | BookStack | 70.1 s, 34.5 s | 3.7 s, 4.0 s |
| Find the unused code | LNbits | 42.5 s | 21.9 s |

Projects where nothing is found gain little in the second step.

## What this shows

* Well kept projects have little unused code that can be found this way. Six of the thirty five had none.
* The mistakes came from code that is called without its name being written down. There will be more ways to do that than we know. So run your tests after a cleanup, and please report what it got wrong.
