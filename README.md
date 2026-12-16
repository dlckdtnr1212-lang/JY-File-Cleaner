# JY File Cleaner v2.0

**Developed by JYrun** · 개인 및 업무용 무료 Windows 파일 관리 프로그램

디스크 사용량을 분석하고, 다운로드 파일을 분류하고, 중복 파일과 유사 사진을 찾아 비교할 수 있습니다. 정리 작업은 검사 결과와 이동 대상을 확인한 뒤 실행하세요.

[정식판 다운로드](https://github.com/dlckdtnr1212-lang/JY-File-Cleaner/releases/tag/v2.0) · [공식 블로그](https://blog.naver.com/asdfgh1) · [오류 제보](https://github.com/dlckdtnr1212-lang/JY-File-Cleaner/issues)

![JY File Cleaner 통합 대시보드](images/01-dashboard.webp)

## 8개 메뉴

| 메뉴 | 주요 기능 |
| --- | --- |
| 통합 대시보드 | 드라이브 상태, 정리 가능 용량, 검토할 파일과 최근 작업의 요약을 확인합니다. |
| 디스크·파일 정리 | 임시 파일·캐시·오래된 로그 후보, 대용량 파일·폴더 TOP 20, 빈 폴더와 0바이트 파일을 찾습니다. |
| 다운로드 스마트 정리 | 다운로드 폴더의 파일을 유형별로 분류하고, 이동 계획을 확인한 뒤 정리합니다. |
| 중복 파일 정밀 탐색 | 파일 크기, 빠른 해시, 전체 SHA-256 순으로 내용이 같은 파일을 찾아 남길 사본을 확인합니다. |
| 유사 사진 탐색 | dHash로 시각적으로 비슷한 사진을 찾고 두 장씩 나란히 비교합니다. |
| 파일 편의 도구 | 파일명 일괄 변경, JPEG·PNG·WebP 변환과 크기 조정, EXIF 정보 확인을 지원합니다. |
| 백업·폴더 비교 | 폴더나 ZIP을 기준으로 파일의 일치·변경·누락·신규 항목을 비교하고 CSV·JSON으로 저장합니다. |
| 설명서 및 안전 정보 | 메뉴별 사용법과 보호 규칙, 버전 및 라이선스 정보를 확인합니다. |

## 화면 미리보기

| 디스크·파일 정리 | 다운로드 스마트 정리 |
| --- | --- |
| ![디스크·파일 정리 화면](images/02-disk-cleaner.webp) | ![다운로드 스마트 정리 화면](images/03-download-organizer.webp) |

| 유사 사진 탐색 | 파일 편의 도구 |
| --- | --- |
| ![유사 사진 탐색 화면](images/04-similar-photos.webp) | ![파일 편의 도구 화면](images/05-file-tools.webp) |

![설명서 및 안전 정보 화면](images/06-safety-guide.webp)

## 다운로드 및 실행

1. Windows 10 또는 11 x64에서 [Microsoft Visual C++ v14 Redistributable(x64)](https://aka.ms/vc14/vc_redist.x64.exe)를 설치합니다. VC DLL 오류가 나거나 창이 열리기 전에 종료되면 공식 설치 프로그램으로 설치 또는 복구하세요. [Microsoft 지원 버전 안내](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist/)
2. 8개 메뉴 화면에는 [Microsoft Edge WebView2 Evergreen Runtime](https://developer.microsoft.com/microsoft-edge/webview2/#download-section)이 필요합니다. 미감지 안내에서 **예**를 누르면 공식 설치 페이지가 열리고, **아니오**를 누르면 기본 Tkinter 화면으로 계속합니다. `JY_File_Cleaner_v2.0.exe --classic`으로 Tkinter를 직접 열 수도 있습니다.
3. [v2.0 정식판 Release](https://github.com/dlckdtnr1212-lang/JY-File-Cleaner/releases/tag/v2.0)에서 ZIP을 받아 아래 SHA-256을 확인하고 전체 압축을 풉니다. EXE와 `_internal` 폴더를 같은 위치에 두고 `JY_File_Cleaner_v2.0.exe`를 실행합니다. Python 런타임은 ZIP에 포함됩니다.

- ZIP 파일 `JY_File_Cleaner_v2.0.zip` · 26,705,269바이트
- ZIP SHA-256 `b70e64a40d45c784a289f23809fb0127920f07bf840b8ce9c4b93dd5c0265343`
- Windows 10 Pro x64에서 압축 해제와 WebView2·Tkinter 실행을 확인했습니다. Windows 11, VC·WebView2가 설치되지 않은 PC, Python이 완전히 미설치된 별도 PC는 실기기 검증 범위에 포함되지 않았습니다.

PowerShell에서 파일의 해시를 확인할 수 있습니다.

```powershell
Get-FileHash .\JY_File_Cleaner_v2.0.zip -Algorithm SHA256
```

## 안전하게 사용하기

- 검사 결과, 경로, 실제 이동 대상을 확인하세요. 시뮬레이션은 작업 전에 계획을 보여 줍니다.
- 클라우드 동기화 경로와 시스템·프로그램 의존 파일에 보호 규칙이 적용됩니다. 작업 버튼이 비활성화되면 표시된 사유를 확인하세요.
- 중복 그룹의 마지막 사본은 보호합니다. 유사 사진은 내용이 다른 파일일 수 있으므로 각각 확인하세요.
- 다운로드 정리에서 같은 이름이 이미 있으면 번호를 붙여 덮어쓰기를 방지합니다.
- 삭제 기능은 Windows 휴지통 이동을 사용합니다. 복원 가능 여부는 Windows 설정과 환경에 따라 다르므로 중요한 파일은 별도로 백업하세요.

## 라이선스 및 제3자 고지

JY File Cleaner는 개인 및 업무용으로 무료 제공됩니다. Copyright © 2026 JYrun. 제3자 구성은 각 라이선스를 따릅니다. ZIP에 동봉된 `THIRD_PARTY_NOTICES.md`, `DISTRIBUTION.md`, `licenses/CPython-3.14.7/LICENSE.txt`에서 적용 조건과 원문을 확인할 수 있습니다.

이 소프트웨어를 다운로드·설치 또는 실행하면 동봉 라이선스와 CPython Windows 추가 조건에 포함된 Microsoft Distributable Code 보호 조건에 동의하게 됩니다. 허용된 제3자 재배포 시에는 원문·저작권·상표·특허 고지를 유지하고 외부 사용자 및 하위 재배포자에게 같은 수준 이상의 보호 조건을 적용해야 합니다. Microsoft의 출처나 승인을 오인시키는 표시, 허용 플랫폼 밖에서의 배포, 악성·기만·불법 프로그램에의 포함 및 해당 Microsoft 코드에 Excluded License가 적용되도록 하는 행위는 허용되지 않습니다. [CPython Windows 추가 조건](https://raw.githubusercontent.com/python/cpython/v3.14.7/PC/crtlicense.txt)

ZIP의 `DISTRIBUTION.md`에 표시된 내부 검증 상태는 패키징 당시의 기록이며, 현재 공개 상태와 무결성 정보는 [정식판 Release](https://github.com/dlckdtnr1212-lang/JY-File-Cleaner/releases/tag/v2.0)에서 확인할 수 있습니다.

**Developed by JYrun** · [공식 블로그](https://blog.naver.com/asdfgh1) · [이전 베타 Release](https://github.com/dlckdtnr1212-lang/JY-File-Cleaner/releases/tag/v2.0-beta)
