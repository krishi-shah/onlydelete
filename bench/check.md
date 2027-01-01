# What the check says about real pull requests in other languages

We searched GitHub for merged pull requests with "remove unused code" or "remove dead code" in the title, in projects with at least 300 stars whose main language is not Python. We took at most five for each language, at most one for each project, and none that changed more than 60 files. That gave 48 pull requests. The rules for exports and for methods declared in C++ classes were added after a first look at them.

| | Count |
| --- | --- |
| Pull requests | 48 |
| Proved to only delete | 5 |
| Pull requests that also add lines | 34 |

The check passes a pull request only if every file in it passes. So it helps to look at the files too. These are the files in one of the 16 languages:

| What happened to the file | Files | Result |
| --- | --- | --- |
| Deleted as a whole | 157 | passed |
| Whole functions, types, imports and so on removed | 203 | passed |
| Lines were added too | 196 | rejected |
| Only lines removed, but not proved | 137 | rejected |

Another 150 files were of other kinds, such as settings, styles and documents.

Of the 137 files, 107 lost something that is not a whole unit, such as a field of a struct, a parameter or a case of a `match`. In 17, the parser could not read the file. In the other 13, the same file still uses the name, or the method overrides another one.

One of them shows why this matters. A cleanup in Trino removed the method `process(Node)` from several classes that have a second method with the same name. If a call to it were left, it could now reach the other method without any error. The check cannot rule that out, so it asks a person to look.

## Cleanups made by `onlydelete clean`

The check also accepts every file that `clean` changed in eleven of the projects in [clean.md](clean.md): Hugo, Memos, LNbits, Juice Shop, Redash, OkHttp, Uptime Kuma, Nikola, Excalidraw, ripgrep and Redis, where nothing was deleted.
