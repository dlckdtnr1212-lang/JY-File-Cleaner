# JY File Cleaner

[Download v2.6.0 for Windows](https://github.com/dlckdtnr1212-lang/JY-File-Cleaner/releases/download/v2.6.0/JY_File_Cleaner_v2.6.0.zip) · [한국어](https://github.com/dlckdtnr1212-lang/JY-File-Cleaner/blob/main/README.ko.md) · [Release notes](https://github.com/dlckdtnr1212-lang/JY-File-Cleaner/releases/tag/v2.6.0) · [Official blog](https://blog.naver.com/asdfgh1)

**v2.6.0 stable release.** Adds PDF and document tools, photo editing, file integrity checks, and manual project backups. Verified on Windows 10 x64. Windows 11 device testing remains pending.

See what takes up space, find duplicate files and similar photos, and tidy up Downloads. Review proposed changes before you approve them, and keep folders you want to protect out of cleanup.

Developed by JYrun. Free for personal and business use.

![Dashboard with scan summary and quick actions](images/v2.6.0/en/01-dashboard.png)

These screenshots were captured from v2.6.0 WebView2 using sample files. [Earlier screenshots](images/v2.5.0/en) remain available.

## Get started

1. On Windows x64, install [Microsoft Visual C++ v14 Redistributable (x64)](https://aka.ms/vc14/vc_redist.x64.exe) and [Microsoft Edge WebView2 Evergreen Runtime](https://developer.microsoft.com/microsoft-edge/webview2/#download-section) for the nine-menu interface.
2. Extract the entire ZIP to a folder of its own. Run `JY_File_Cleaner.exe` with `_internal` beside it. Python is included in the ZIP.
3. To switch languages, open **Help & Safety → Display language**, save your choice, and reopen the app. To try your first scan, choose a folder in **Disk & File Cleanup**.

## Find and clean up files

- **Dashboard.** See the results of your latest disk scan and jump to cleanup suggestions, large files, protected items, or a frequently used tool.
- **Disk & File Cleanup.** Scan a drive or folder, then use the largest files and folders lists, the folder map, or file-type statistics to see where space went. Review empty folders and zero-byte files separately before sending anything to the Recycle Bin.
- **File Search.** Search by name, extension, size, or date. Use **Search within results** to refine a completed search. Copy paths or export supported lists as TXT or CSV. The same menu can group possible file versions and suggest related documents based on filenames.

![File Search in a sample project](images/v2.6.0/en/02-search.png)

## Organize and copy files

In **Smart Organization**, choose Downloads or another folder. Sort by category, your own extension rules, or photo capture date. To collect files from several folders, choose a destination and preview the copy or move. For an external drive, use **Safe Copy** to check space and conflicts and verify the copied file contents.

![Smart Organization groups downloads by file type](images/v2.6.0/en/03-smart.png)

![Safe Copy preflight and destination controls](images/v2.6.0/en/09-safe-copy.png)

## Compare duplicates and photos

- **Duplicate Finder.** Scan for exact duplicates, review the suggested file to keep, then select the copies you want to recycle. Preview the cleanup first. At least one verified copy must remain.
- **Similar Photos.** Choose a photo folder and a similarity threshold. Open **Compare** and look at the photos side by side before choosing which ones to keep. Use this comparison for near-matches such as resized or burst photos.

![Exact duplicate groups and copy review](images/v2.6.0/en/04-duplicates.png)

![Similar Photos comparison with a rotated copy](images/v2.6.0/en/05-photos.png)

## Rename, convert, and compare

- **File Tools.** Preview batch renames using replacement text, prefixes, suffixes, or numbering. Convert or resize images as new copies, or view photo details such as capture date and camera settings.
- **Backup & Folder Compare.** Compare two folders or a ZIP against a folder. Filter new, missing, or changed items and export a report. For a before-and-after check, record the folder state before cleanup and compare it afterward. A matching row is a comparison result for the checks shown.

![Comparison paths and comparison modes in Backup and Folder Compare](images/v2.6.0/en/08-compare.png)

## Expanded tools

**PDF & Documents** appears immediately before **Help & Safety** in WebView2. The expanded tools below use WebView2. Classic Tkinter recovery provides a separate set of basic tools.

### PDF & Documents

![PDF merge queue and page editing tools](images/v2.6.0/en/06-pdf.png)

Standard operations support unencrypted PDFs. Forms, digital signatures, attachments and active content are outside the supported scope. Depending on the tool, links and annotations are omitted or the input is blocked. Check each tool for size and page limits.

- **Merge PDFs.** Merge standard PDFs in list order and save a copy.
- **Rotate PDF pages.** Rotate all or selected pages clockwise in 90° steps from their current orientation.
- **Split PDF.** Split into up to 200 PDFs by individual page or selected ranges.
- **Extract or remove PDF pages.** Use page numbers starting at 1 to extract or remove pages in a copy. Secure redaction is outside the supported scope.
- **Convert photos to PDF.** Place one JPG or PNG per page in the selected order. EXIF orientation is corrected and transparent areas are filled with white.
- **Reorder PDF pages.** Move page numbers up or down and save a copy with every page included once.
- **Reduce PDF size losslessly.** Compress supported PDF page streams losslessly. Image encoding and resolution are preserved. A copy is saved only if it is smaller.
- **Convert PDF to JPG or PNG.** Render selected pages or the entire standard PDF to one JPG or PNG per page, up to 200 pages. JPG uses lossy encoding.
- **Set or remove a PDF password.** Set an AES-256 password on a standard PDF. Removing a password from a supported AES-256 PDF requires permission and a valid password.
- **Extract PDF text.** Copy existing PDF text or save it as TXT. OCR is outside the supported scope. Layout and reading order can differ in tables and columns.

### Photo and image tools

![Photo crop settings and preview controls](images/v2.6.0/en/07-image.png)

- **Stitch photos together.** Arrange JPG or PNG photos horizontally or vertically. Review the order, alignment and padding before saving.
- **Fit an image to a target file size.** Set a byte target for one image. JPEG and WebP use quality settings and optional downscaling. PNG target sizes are not guaranteed.
- **Remove photo metadata.** Re-create a JPEG or WebP from its pixels and verify removal of supported metadata. Review visible information and the filename separately.
- **Batch rotate photos.** Correct EXIF orientation and save still JPG, PNG or WebP copies rotated by 90°, 180° or 270°.
- **Batch crop photos.** Choose a crop ratio and anchor for still JPG, PNG or WebP photos, review the crop area and save copies.
- **Batch watermark photos.** Preview the position, size and opacity of Korean or English text or a PNG logo on still JPG, PNG or WebP photos.

### File Tools

- **Convert text encoding.** Preview TXT, CSV, TSV or LOG contents before saving a copy in another encoding. Characters already lost cannot be recovered.
- **File integrity check.** Run a read-only structure check on supported PDF, ZIP, DOCX, XLSX, PPTX and image files. Coverage differs by format.
- **Manual Project Backup.** Review the source, destination and exclusions before creating a ZIP with ZIP64 support. It preserves relative paths and empty folders and verifies CRC and SHA-256. Restoring NTFS permissions, alternate data streams and original timestamps is outside the supported scope.

![Manual Project Backup preview with file count and destination](images/v2.6.0/en/10-backup.png)

### Search, similar photos and folder comparison

- **Send search results to tools.** Send compatible File Search selections to PDF, image, text encoding or file integrity tools. Review the input in the destination tool before starting.
- **Find similar rotated photos.** Enable rotated photos in Similar Photos to compare 90°, 180° and 270° orientations. Review the side-by-side comparison before choosing what to keep.
- **Compare ZIP and folder contents.** Compare a ZIP with a folder or compare two folders in read-only mode. Path and size matches, sample matches and full SHA-256 matches are reported separately. ZIP64 and split ZIP files are outside the comparison scope.

## Protect folders and review changes

Register folders you want to keep out of cleanup. Use **Quick access** to return to favorites or recent folders. Review completed actions in **Cleanup History** and use the restore preview for eligible moves. Use the built-in **Help & Safety** menu for the manual and protection settings.

## Update to a new version

If the **WebView2 interface in your current version opens normally**, use **Help & Safety → Check for updates** or accept the update when it is offered. The updater verifies the official ZIP and installs it in a separate folder with your approval. The public update path to v2.6.0 awaits separate verification. Finish your work and close the current app normally to start the new version.

If you see a blank window, use Tkinter, or run an older version, **close the old app, download the v2.6.0 ZIP, and extract it to a new folder**. Run `JY_File_Cleaner.exe` beside `_internal`. With either update method, language settings, history, protected folders, and favorites carry over under the same Windows profile. Create a shortcut to the executable in the new folder.

Use `--classic` to open Tkinter directly.

## Download verification and licenses

The ZIP is **32,311,192 bytes**. Compare the SHA-256 of `JY_File_Cleaner_v2.6.0.zip` with the [official checksum file](https://github.com/dlckdtnr1212-lang/JY-File-Cleaner/releases/download/v2.6.0/SHA256_CHECKSUMS.txt).

Copyright © 2026 JYrun. Third-party components keep their own licenses. See the [distribution terms](DISTRIBUTION.md), [third-party notices](THIRD_PARTY_NOTICES.md), and [CPython license and Windows redistribution terms](licenses/CPython-3.14.7/LICENSE.txt).

For reference, **v2.4.0** took a median **6.506 seconds** to search 100,000 sample files in three runs on Windows 10 Pro x64 (build 19045), Ryzen 5 5600, WebView2 159.0.4402.55, and a SATA NTFS drive. The system cache was left in place between runs. Search time can vary with the drive and files. This figure applies to v2.4.0.
