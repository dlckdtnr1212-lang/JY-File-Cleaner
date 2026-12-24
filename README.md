# JY File Cleaner

[Download v2.5.1 for Windows](https://github.com/dlckdtnr1212-lang/JY-File-Cleaner/releases/download/v2.5.1/JY_File_Cleaner_v2.5.1.zip) · [한국어](https://github.com/dlckdtnr1212-lang/JY-File-Cleaner/blob/main/README.ko.md) · [Release notes](https://github.com/dlckdtnr1212-lang/JY-File-Cleaner/releases/tag/v2.5.1) · [Official blog](https://blog.naver.com/asdfgh1)

**v2.5.1 maintenance update.** When WebView2 reports a startup failure, the app displays the error log path and lets you open the classic Tkinter interface or exit. This recovery was verified on Windows 10. Testing on a Windows 11 device remains pending, and the cause of the reported blank window is still unknown.

See what takes up space, find duplicate files and similar photos, and tidy up Downloads. Review proposed changes before you approve them, and keep folders you want to protect out of cleanup.

Developed by JYrun. Free for personal and business use.

![Dashboard with disk usage and cleanup categories](images/v2.5.0/en/01-dashboard.png)

The feature screenshots show v2.4.0. The update screenshots show v2.5.0.

## Get started

1. On Windows x64, install [Microsoft Visual C++ v14 Redistributable (x64)](https://aka.ms/vc14/vc_redist.x64.exe) and [Microsoft Edge WebView2 Evergreen Runtime](https://developer.microsoft.com/microsoft-edge/webview2/#download-section) for the eight-menu interface.
2. Extract the entire ZIP to a folder of its own. Run `JY_File_Cleaner.exe` with `_internal` beside it. Python is included in the ZIP.
3. To switch languages, open **Help & Safety → Display language**, save your choice, and reopen the app. To try your first scan, choose a folder in **Disk & File Cleanup**.

## Find and clean up files

- **Dashboard.** See the results of your latest disk scan and jump to cleanup suggestions, large files, protected items, or a frequently used tool.
- **Disk & File Cleanup.** Scan a drive or folder, then use the largest files and folders lists, the folder map, or file-type statistics to see where space went. Review empty folders and zero-byte files separately before sending anything to the Recycle Bin.
- **File Search.** Search by name, extension, size, or date. Use **Search within results** to refine a completed search. Copy paths or export supported lists as TXT or CSV. The same menu can group possible file versions and suggest related documents based on filenames.

![Disk cleanup with review categories](images/v2.5.0/en/02-disk.png)

![Disk space by file type and extension](images/v2.5.0/en/02b-disk-chart.png)

## Organize and copy files

In **Smart Organization**, choose Downloads or another folder. Sort by category, your own extension rules, or photo capture date. To collect files from several folders, choose a destination and preview the copy or move. For an external drive, use **Safe Copy** to check space and conflicts and verify the copied file contents.

![Smart Organization preview](images/v2.5.0/en/03-smart.png)

## Compare duplicates and photos

- **Duplicate Finder.** Scan for exact duplicates, review the suggested file to keep, then select the copies you want to recycle. Preview the cleanup first. At least one verified copy must remain.
- **Similar Photos.** Choose a photo folder and a similarity threshold. Open **Compare** and look at the photos side by side before choosing which ones to keep. Use this comparison for near-matches such as resized or burst photos.

![Duplicate groups and suggested files to keep](images/v2.5.0/en/04-duplicates.png)

![Similar photo groups](images/v2.5.0/en/05-photos.png)

![Side-by-side photo comparison](images/v2.5.0/en/05b-photo-compare-125.png)

## Rename, convert, and compare

- **File Tools.** Preview batch renames using replacement text, prefixes, suffixes, or numbering. Convert or resize images as new copies, or view photo details such as capture date and camera settings.
- **Backup & Folder Compare.** Compare two folders or a ZIP against a folder. Filter new, missing, or changed items and export a report. For a before-and-after check, record the folder state before cleanup and compare it afterward. A matching row is a comparison result for the checks shown.

![Batch rename and image tools](images/v2.5.0/en/06-tools.png)

![Backup and folder comparison results](images/v2.5.0/en/07-compare.png)

## Protect folders and review changes

Register folders you want to keep out of cleanup. Use **Quick access** to return to favorites or recent folders. Review completed actions in **Cleanup History** and use the restore preview for eligible moves. Use the built-in **Help & Safety** menu for the manual and protection settings.

![Help and safety settings](images/v2.5.0/en/08-help-and-safety.png)

## Update to a new version

If the **v2.5.0 WebView2 interface opens normally**, use **Help & Safety → Check for updates** or accept the update when it is offered. The app verifies the official ZIP and installs it in a separate folder with your approval. Finish your work and close the current app normally to start the new version.

If you see a blank window, use Tkinter, or run an older version, **close the old app, download the v2.5.1 ZIP, and extract it to a new folder**. Run `JY_File_Cleaner.exe` beside `_internal`. With either update method, language settings, history, protected folders, and favorites carry over under the same Windows profile. Create a shortcut to the executable in the new folder.

Use `--classic` to open Tkinter directly.

![Update installation approval](images/v2.5.0/en/11-update-approval.png)

![Separate installation and restart guidance](images/v2.5.0/en/12-separate-install.png)

## Download verification and licenses

The ZIP is **26,963,324 bytes**. Compare the SHA-256 of `JY_File_Cleaner_v2.5.1.zip` with the [official checksum file](https://github.com/dlckdtnr1212-lang/JY-File-Cleaner/releases/download/v2.5.1/SHA256_CHECKSUMS.txt).

Copyright © 2026 JYrun. Third-party components keep their own licenses. See the [distribution terms](DISTRIBUTION.md), [third-party notices](THIRD_PARTY_NOTICES.md), and [CPython license and Windows redistribution terms](licenses/CPython-3.14.7/LICENSE.txt).

For reference, **v2.4.0** took a median **6.506 seconds** to search 100,000 sample files in three runs on Windows 10 Pro x64 (build 19045), Ryzen 5 5600, WebView2 159.0.4402.55, and a SATA NTFS drive. The system cache was left in place between runs. Search time can vary with the drive and files. This figure applies to v2.4.0.
