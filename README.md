# JY File Cleaner v2.3.0

[한국어](README.ko.md) · [Download v2.3.0](https://github.com/dlckdtnr1212-lang/JY-File-Cleaner/releases/tag/v2.3.0) · [Official blog](https://blog.naver.com/asdfgh1)

Developed by JYrun. Free for personal and business use on Windows x64.

[![Dashboard in English](images/v2.3.0/10_english_dashboard.png)](images/v2.3.0/10_english_dashboard.png)

Captured in the v2.3.0 WebView2 app using synthetic test files.

## What’s new

- One executable with Korean and English display languages.
- Search files and refine the entire previous completed result. Start a fresh search to find new or changed files. The app rechecks files before actions.
- Review file version groups and related documents, copy to an external drive after preview and approval, and compare folder structure before and after cleanup.

The WebView2 interface includes Dashboard, Disk & File Cleanup, Smart Organization, Duplicate Finder, Similar Photos, File Tools, Backup & Folder Compare, and Help & Safety. Confirm paths and review the plan before applying file operations.

## Install and change language

1. Install or repair the Microsoft [Visual C++ v14 Redistributable (x64)](https://aka.ms/vc14/vc_redist.x64.exe) if needed. The eight-menu interface also requires the [WebView2 Evergreen Runtime](https://developer.microsoft.com/microsoft-edge/webview2/#download-section).
2. Download and fully extract `JY_File_Cleaner_v2.3.0.zip`. Keep `_internal` next to `JY_File_Cleaner_v2.3.0.exe`. Python is included.
3. Select **Help & Safety → Display language**, save English, then restart. Launch with `--classic` for Tkinter, which has its own display-language selector. Korean is the default and is used if the language catalog cannot be loaded.

## Verification and performance

On Windows 10 Pro x64, the BUILD-22 Korean and BUILD-23 English packages were measured three times each on the same 100,000 synthetic NTFS files. Median full-search completion was 6.22 → 6.58 seconds and the first result appeared in 59.9 → 71.5 milliseconds. Median filtering within results was at most 81 milliseconds across four tested conditions. These are local measurements. Windows 11, a separate PC without Python, computers without the required VC or WebView2 runtimes and runtime recovery on those computers, and real external file systems and cloud accounts were outside the test coverage.

## File integrity and license

The ZIP is **26,929,663 bytes**. SHA-256 `292fadcfcfe04d8ee94fedf2074b2f21a1ead6a51817afe3e1e2720c7da7ae36`.

Copyright © 2026 JYrun. Each third-party component retains its license. By downloading, installing, or running this software you agree to the included licenses and the protection terms for Microsoft Distributable Code in the Windows CPython conditions. Permitted redistribution must preserve copyright, trademark, patent and license notices and pass on equivalent protection terms to downstream recipients. See [Distribution](DISTRIBUTION.md), [Third-party notices](THIRD_PARTY_NOTICES.md), and the [bundled CPython license](licenses/CPython-3.14.7/LICENSE.txt). The ZIP contains the BUILD-23 packaging-time approval status. The GitHub release page shows the current publication status.

## Feature screenshots

Select a screenshot to open the full-size PNG.

| File search results | Extension statistics and folder treemap |
| --- | --- |
| [![File search results](images/v2.3.0/02_file_search.png)](images/v2.3.0/02_file_search.png) | [![Extension statistics and folder treemap](images/v2.3.0/03_storage_analysis.png)](images/v2.3.0/03_storage_analysis.png) |

| Exact duplicate results | Similar photo comparison |
| --- | --- |
| [![Exact duplicate results](images/v2.3.0/04_duplicate_files.png)](images/v2.3.0/04_duplicate_files.png) | [![Similar photo comparison](images/v2.3.0/05_similar_photos.png)](images/v2.3.0/05_similar_photos.png) |

| Smart Organization results | File versions and related documents |
| --- | --- |
| [![Smart Organization results](images/v2.3.0/06_smart_downloads.png)](images/v2.3.0/06_smart_downloads.png) | [![File versions and related documents](images/v2.3.0/07_file_versions.png)](images/v2.3.0/07_file_versions.png) |

| Safe Copy preflight results | Protected folders and cleanup history |
| --- | --- |
| [![Safe Copy preflight results](images/v2.3.0/08_safe_copy.png)](images/v2.3.0/08_safe_copy.png) | [![Protected folders and cleanup history](images/v2.3.0/09_file_protection.png)](images/v2.3.0/09_file_protection.png) |

The Safe Copy image shows preflight results for synthetic files on a local NTFS destination.
