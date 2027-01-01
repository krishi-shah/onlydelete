# Phase 2 decision: no go

The rule was set before any scan. Go only if at least 80% of the candidates look truly dead, **and** at least 3 of 5 apps have 100 or more removable lines. The apps and commits in [repos.toml](repos.toml) were committed before the first scan.

## Result after one round of work on the gates

| App | Candidates | Removable lines |
| --- | --- | --- |
| LNbits | 18 | 148 |
| Redash | 3 | 23 |
| ArchiveBox | 2 | 9 |
| mycli | 0 | 0 |
| spotDL | 0 | 0 |

One app of five reached 100 lines. The rule needed three. There are 23 candidates in total, so the planned hand check of 50 was not possible, and it could not have changed the result.

## Check on two apps the scanner had never seen

The gates were improved after looking at the five apps, so those five cannot show how well it works elsewhere. The two reserve apps can.

| App | Candidates | Clearly in use |
| --- | --- | --- |
| healthchecks | 5 | 4: methods that Django calls on URL converters |
| Nikola | 10 | 6: plugins and extensions that are loaded by name, and a helper that one of them uses |

At least 10 of 15 were wrong. The other five were not judged.

## Is the scanner just too careful?

Partly, but it is not the main reason. As an upper limit, these are the lines in functions, classes and methods without a decorator that Vulture 2.17 reports outside the tests. Many of them are in use.

| App | Lines at most |
| --- | --- |
| LNbits | 6,740 |
| ArchiveBox | 2,907 |
| Redash | 154 |
| spotDL | 131 |
| mycli | 3 |

mycli cannot reach 100 lines at all. Redash and spotDL could only do so if nearly every report were right. Being less careful would also add more wrong deletions, and the check above shows there are too many already.

## What we learned

* Well kept applications contain little dead code that can be found without running them.
* Frameworks call code in more ways than a fixed list of rules can cover.
* The plan used Vulture to find candidates and our own graph to confirm each one. The graph has to agree anyway, so Vulture added nothing and was left out of the scanner.

The scanner came back later as `onlydelete clean`, with stricter rules. See [clean.md](clean.md).
