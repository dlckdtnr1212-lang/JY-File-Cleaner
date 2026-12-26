# JY File Cleaner v2.6.0 실행 및 배포 안내

Copyright (c) 2026 JYrun. 무료 개인·업무용.

## 실행 전 설치

1. Windows x64에 지원되는 최신 **Microsoft Visual C++ v14 Redistributable(x64)**가 필요합니다. 이미 설치되어 있으면 ZIP 압축 해제로 진행합니다. `VCRUNTIME140.dll` 또는 `VCRUNTIME140_1.dll` 오류가 표시되거나 창이 열리기 전에 종료되면 공식 설치 프로그램으로 설치 또는 복구한 뒤 다시 실행합니다. 이 런타임은 Tkinter 실행에도 필요합니다. [Microsoft 공식 x64 설치 파일](https://aka.ms/vc14/vc_redist.x64.exe) · [지원 버전 안내](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist/)
2. 9개 메뉴 화면에는 **Microsoft Edge WebView2 Evergreen Runtime**이 필요합니다. 미감지 안내에서 **예**를 선택하면 Microsoft 설치 페이지가 열립니다. 설치 후 앱을 다시 실행합니다. **아니오**를 선택하거나 `JY_File_Cleaner.exe --classic`을 실행하면 Tkinter 화면으로 시작합니다. [Microsoft Evergreen 다운로드](https://developer.microsoft.com/microsoft-edge/webview2/#download-section) · [Microsoft 런타임 안내](https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/distribution)
3. ZIP 전체를 쓰기 가능한 폴더에 풀고 `JY_File_Cleaner.exe`를 실행합니다. EXE와 `_internal` 폴더를 함께 둡니다. Python 런타임은 ZIP에 들어 있습니다.

## Windows CPython 배포 조건

Windows CPython 바이너리에 링크된 Microsoft Distributable Code에는 추가 조건이 적용됩니다. Microsoft의 저작권·상표·특허 고지를 유지해야 합니다. Microsoft가 제품을 제공하거나 승인한 것으로 보이게 하는 표시, Microsoft가 지원하는 플랫폼 범위를 벗어난 배포, 악성·기만·불법 프로그램에 포함하는 행위가 제한됩니다.

공개 배포 전에 배포 주체가 적용되는 Microsoft 약관과 권리 근거를 확정하고, 외부 최종 사용자와 재배포자가 Microsoft의 요구 수준 이상으로 코드를 보호하는 조건에 동의하도록 해야 합니다. 기존 공개 고지와 재배포 조건을 유지합니다. [동봉 Windows CPython 원문](licenses/CPython-3.14.7/LICENSE.txt) · [Microsoft 재배포 조건](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files) · [구성별 고지](THIRD_PARTY_NOTICES.md)

## 시험 환경

Windows 10 Pro x64에서 VC x64와 WebView2가 설치된 상태를 시험했습니다. Windows 11, VC 런타임 미설치 PC, WebView2 런타임 미설치 PC, Python이 완전히 설치되지 않은 별도 PC는 실기기 검증 범위에 포함되지 않았습니다.

## v2.6.0 기능 범위

v2.6.0의 WebView2 화면은 9개 메뉴이며 PDF·문서 도구는 설명서 및 안전 정보 바로 앞에 있습니다. Windows 11 실기 검증은 남아 있습니다. PDF를 JPG·PNG로 변환할 때 Windows의 Windows.Data.Pdf 및 .NET Framework를 사용합니다. WebView2 Evergreen, Visual C++ x64 재배포 런타임, .NET Framework는 별도로 제공되는 운영체제 또는 Microsoft 구성입니다.

- **PDF·문서 도구.** PDF 합치기 · PDF 페이지 회전 · PDF 나누기 · PDF 페이지 추출·삭제 · 사진을 PDF로 변환 · PDF 페이지 순서 변경 · PDF 무손실 용량 줄이기 · PDF를 JPG·PNG로 변환 · PDF 비밀번호 설정·제거 · PDF 텍스트 추출.
- **사진·이미지 도구.** 사진 이어 붙이기 · 이미지 목표 용량 맞추기 · 사진 개인정보 메타데이터 제거 · 사진 일괄 회전 · 사진 일괄 자르기 · 사진 일괄 워터마크.
- **파일 편의 도구.** 텍스트 인코딩 변환 · 손상 파일 탐색 · 프로젝트 수동 백업.
- **검색·유사 사진·폴더 비교.** 검색 결과를 도구로 전달 · 회전 유사 사진 탐색 · ZIP·폴더 내용 비교.

일반 PDF 도구는 지원 구조가 제한됩니다. 수동 백업은 ZIP64를 지원하며 ZIP·폴더 비교의 ZIP64 지원 범위와 구분됩니다. 각 파일 형식 및 항목별 제한은 [한국어 사용 안내](README.ko.md#확장-도구-안내)를 확인하세요.

## 언어 선택

기본값은 한국어입니다. WebView2의 **설명서 및 안전 정보** 또는 Tkinter 상단에서 English를 선택하고 저장한 뒤 재시작합니다. 파일명·경로·기존 이력 원문과 Windows 자체 문구는 원래 언어로 표시될 수 있습니다.

## English setup and distribution

Windows x64 requires the Microsoft Visual C++ v14 Redistributable (x64) for both interfaces. The nine-menu interface also requires the Microsoft Edge WebView2 Evergreen Runtime. Use the official links above for installation or repair. Run `JY_File_Cleaner.exe --classic` to use Tkinter. The archive includes Python. Keep the executable and the `_internal` directory together.

Korean is the default. Select English in **Help & Safety** or in the Tkinter language control, save and restart. File and folder names, historical records, and Windows text may appear in their original language.

### Feature scope in v2.6.0

v2.6.0 has nine WebView2 menus, with PDF & Documents immediately before Help & Safety. Windows 11 device testing remains pending. PDF-to-image conversion uses Windows.Data.Pdf and .NET Framework. Windows provides or Microsoft separately distributes WebView2 Evergreen, the Visual C++ x64 Redistributable, and .NET Framework.

- **PDF & Documents.** Merge PDFs · Rotate PDF pages · Split PDF · Extract or remove PDF pages · Convert photos to PDF · Reorder PDF pages · Reduce PDF size losslessly · Convert PDF to JPG or PNG · Set or remove a PDF password · Extract PDF text.
- **Photo and image tools.** Stitch photos together · Fit an image to a target file size · Remove photo metadata · Batch rotate photos · Batch crop photos · Batch watermark photos.
- **File Tools.** Convert text encoding · File integrity check · Manual Project Backup.
- **Search, similar photos and folder comparison.** Send search results to tools · Find similar rotated photos · Compare ZIP and folder contents.

Standard PDF tools support a limited set of document structures. Manual Project Backup supports ZIP64, while ZIP and folder comparison has its own archive limits. See the [English user guide](README.md#expanded-tools) for format and tool limits.

The bundled Windows CPython license includes conditions for Microsoft Distributable Code. Preserve the original notices and apply the existing downstream protection conditions for permitted redistribution. See the [bundled license](licenses/CPython-3.14.7/LICENSE.txt) and [third-party notices](THIRD_PARTY_NOTICES.md) for the applicable terms. Windows 11 and separate PCs without preinstalled runtime components are outside this release's device test coverage.
