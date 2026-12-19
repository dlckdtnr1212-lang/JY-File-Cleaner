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

## Complete feature guide

The steps below refer to the eight-menu WebView2 interface unless marked **Classic**. Choose a folder you intend to inspect, use the per-menu **How to use** button when needed, and review the proposed paths before approving changes.

### 1. Dashboard

- Use the quick actions for a disk scan, Smart Organization, exact duplicates, similar photos, or batch rename. The dashboard summarizes the latest disk analysis with safe-cleanup candidates, review items, large files, and protected files. Select a summary card to jump to its list, Top 20, or protection controls.
- The dashboard also shows the protection rules and a first-use walkthrough. A large size or an old timestamp alone does not mean a file is safe to remove.

### 2. Disk & File Cleanup

- **Inspect disk usage.** Select a drive or folder and start the scan. Review progress or cancel. The candidate list distinguishes safe cleanup, review, further analysis, and protected items. Use category filters, including temporary and leftover candidates, and read the reason before selecting files. Use the Top 20 tabs to inspect large files and folders separately.
- **Understand space use.** Open the extension statistics for counts and logical bytes by type and extension, including files without extensions. Open the folder treemap to inspect analyzed space, navigate parent and child folders, or reveal a folder in Explorer. Totals describe the scanned scope and can exclude protected, unreadable, or skipped paths.
- **Check empty folders and zero-byte files.** Open the relevant tab and look through the results. Select items, review the simulated cleanup where offered, and approve a move to the Windows Recycle Bin. Empty folders are rechecked for new contents or changed attributes. A zero-byte file can still be necessary. Recycle requires Windows to accept the operation.
- **Search and filter.** In File Search, choose a folder or drive, optionally include subfolders, and combine partial or exact name matching, extensions, minimum/maximum bytes, and created or modified date ranges. Follow progress or cancel. Early rows are read-only while scanning. Completed results show counts, size, exclusions, and errors across pages. Use **Search within results** for new conditions on the full original completed list. Start a new search for new or changed files. Changing the scope or protection rules, cancelling, receiving partial results, or restarting prevents reuse of that completed list.
- **Use and share results.** Open a completed search result, reveal it, or open its parent folder where available. Copy paths or save selected or all supported results, including all pages, as TXT or CSV. This applies to File Search and supported cleanup lists. The app checks current paths and protection before row actions. Listing CSV exports protect cells that could otherwise be interpreted as formulas.
- **Inspect file versions.** Open **File Version Analysis** under File Search and use the folder and subfolder settings above. It groups a normalized base name and extension after removing recognized version suffixes. Dates remain meaningful. Equal-size candidates are checked with SHA-256. Results distinguish content matches, probable relations, and unverified files, with dates and evidence shown. The tool cannot determine the original, latest authoritative copy, or actual editing sequence.
- **Find related documents.** Open **Related Documents** in the same menu. This independent scan groups supported document files by directly shared filename identifiers and shows the evidence, counts, and paginated results. Dates and generic terms are excluded as identifiers. Names, folders, and timestamps can guide review, while document contents and business relationships remain unverified. The candidate limit is 10,000. Narrow the folder if the app reaches the limit.
- **Protect folders and review history.** Register or remove a user-protected folder and review the listed paths. System and detected cloud protection remain in effect. In **Cleanup History**, review the source, destination, outcome, and reason. For eligible moves, open a restore preview for one file or a whole job and confirm. The app rechecks file identity and content, location conflicts, protection, and later actions. Copies and moves without sufficient evidence cannot be restored through this operation.

### 3. Smart Organization

- **Sort a folder.** Start with Downloads or choose another folder. Select the seven basic categories or detailed document grouping, then choose whether to include subfolders. Add or edit, remove, or reset extension-to-folder rules. A matching custom destination takes precedence in the normal category modes. Recursive scans skip existing sorting destinations and protected paths.
- **Sort images by capture date.** Choose year, year/month, or year/month/day. This mode uses the EXIF capture date and puts files without a usable date in the unknown group. You can opt to use the file modification date shown in Windows local time. Date mode uses date-based destinations.
- **Collect files from several folders.** Add sources, choose extensions and a destination, and select **Copy** (default) or **Move**. Optionally include subfolders or preserve paths relative to each source. Use the category filters and name, size, or time sorting to check results, then select files and preview the plan. The preview shows target paths, collisions, and content duplicates where checked. The app can choose a numbered name to avoid a collision, or skip an identical copy in collection mode. Confirm only after reviewing the plan. Moves and move restoration are blocked when the same volume cannot be established.
- **Use Safe Copy for an external drive.** In multi-folder collection, choose an existing destination and open **USB / External Drive Safe Copy**. Select extensions and optionally exclude hidden and temporary files. Run the preflight to review scope, volume, file system, required and available space, conflicts, and skips. After approval, the app rechecks the destination, verifies file contents with SHA-256, and avoids overwriting existing files. FAT32 blocks individual files of 4 GiB or more. The source is kept, and an incomplete temporary copy may remain after interruption or failure. The verification covers file contents. It does not guarantee preservation of permissions, alternate data streams, or timestamps.

### 4. Duplicate Finder

- Select a folder and choose all files, photos, or videos. Start or cancel the scan. Files are grouped by size, sampled with a partial hash, then checked with full SHA-256 where needed. Names and timestamps need not match.
- Review the suggested keeper and potential reclaimable size. No file starts selected. Select copies yourself or use **Auto-select copies**, then run the cleanup simulation and approve recycling if appropriate. Clearing selection and cancelling a scan are separate actions. At least one verified copy must remain, and protected files cannot be removed through the feature.

### 5. Similar Photos

- Select a photo folder and choose a similarity threshold. The app uses perceptual dHash to group visually similar images, including potential burst or resized copies. It can cancel the scan. Choose **Compare** to view two photos, resolution, file size, and the recommended keeper.
- Inspect the photos, choose the keeper yourself if appropriate, and run the preflight before separately approving any recycle action. Selection is retained as you browse groups. Visual similarity does not establish identical content or the right photo to keep. Similar-video detection is unavailable. Videos are supported by storage analysis, Smart Organization, and exact duplicate scanning.

### 6. File Tools

- **Batch rename.** Select a folder, then enter text to find and replace, a prefix or suffix, or sequential numbering. Refresh the preview and check the old/new names, unchanged items, and conflicts before executing. Extensions are preserved, and conflicts block the affected operation.
- **Convert and resize images.** Choose a single file or a batch folder, select JPEG, PNG, or WebP, and choose from the available resizing options. Batch mode supports percentage or width options. Single mode offers dimension preview, original size, preset percentages, width or height with aspect ratio, and quality where applicable. Outputs are new files, with numeric suffixes for name conflicts. Originals are retained. Single conversion reports the actual path and size change.
- **View EXIF.** Choose a photo to see available camera, capture time, exposure, aperture, ISO, dimensions, and GPS-tag presence. Missing metadata is reported and cannot be reconstructed by the viewer.

### 7. Backup & Folder Compare

- **Compare two locations.** Select a source folder or ZIP and a target folder, run the comparison, and filter matching, changed, missing, or new items. Use the available open/reveal actions and export the comparison to CSV or JSON. The folder-to-folder comparison checks size and sampled content. ZIP comparison uses relative paths and sizes. A matching row does not certify full file content.
- **Compare before and after cleanup.** Pick a folder, recursion option, and extension filter and record a baseline. Run the current-state comparison afterward. Review additions, removals, changes, unchanged entries, and count and logical-size differences. Inaccessible items remain unknown. A move can be confirmed by a supported history record or inferred from metadata. These have separate labels. The baseline lives in the session. Record a new one after a relevant protection change or restarting. A cancelled comparison is not published.

### 8. Help & Safety, folder shortcuts, and Classic

- **Help and settings.** Open **Help & Safety** for the manual, protection rules, version, runtime and license information, and the display-language selector. Save Korean or English and restart. Missing catalog data falls back to Korean. Paths, names, previous records, and some Windows or diagnostic text can remain in their original language.
- **Folder selection.** Use the browse dialog or **Quick access** on supported folder fields to choose common locations, manage favorites, or reopen recent folders. Selecting a shortcut only sets the folder field.
- **Classic (Tkinter).** Run with `--classic`, or choose Classic when the app cannot detect WebView2. It has its own language control and disk-cleanup interface, including scan progress and cancellation, group and file views, search within the displayed inventory, category and scope filters, storage/age/duplicate analysis views, file detail, selection, and confirmed Recycle Bin cleanup. Its advanced approval dialog can manage or revoke scoped rules for past project ZIP backups, duplicate copies, project outputs, removed-application remnants, and explicitly remembered file disposals. Review the scope, keeper, and retention options before approval. Classic has a separate feature set from the eight-menu WebView2 interface.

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
