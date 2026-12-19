# JY File Cleaner v2.3.0

[English](README.md) · [v2.3.0 다운로드](https://github.com/dlckdtnr1212-lang/JY-File-Cleaner/releases/tag/v2.3.0) · [공식 블로그](https://blog.naver.com/asdfgh1)

Developed by JYrun. Windows x64용 개인·업무용 무료 파일 관리 프로그램입니다.

[![메인 대시보드](images/v2.3.0/01_dashboard.png)](images/v2.3.0/01_dashboard.png)

합성 시험 파일로 실행한 v2.3.0 WebView2 실제 화면입니다.

## 새 기능

- 단일 실행 파일에서 한국어와 English 표시를 지원합니다.
- 통합 파일 검색과 결과 내 검색을 제공합니다. 이전 완료 목록 전체에 조건을 다시 적용하며, 신규·변경 파일은 새 검색으로 확인합니다. 앱은 파일 작업 직전에 대상을 재확인합니다.
- 파일 버전 계보와 관련 문서를 검토하고, 미리보기와 승인 후 외장 장치로 안전 복사하며, 정리 전후 폴더 구조를 비교할 수 있습니다.

WebView2는 통합 대시보드, 디스크·파일 정리, 스마트 파일 정리, 중복 파일 탐색, 유사 사진 탐색, 파일 편의 도구, 백업·폴더 비교, 설명서 및 안전 정보를 제공합니다. 작업 전에 경로와 계획을 확인하세요.

## 설치와 언어 선택

1. [Microsoft Visual C++ v14 Redistributable(x64)](https://aka.ms/vc14/vc_redist.x64.exe)가 필요합니다. 8개 메뉴 화면에는 [WebView2 Evergreen Runtime](https://developer.microsoft.com/microsoft-edge/webview2/#download-section)도 필요합니다.
2. `JY_File_Cleaner_v2.3.0.zip` 전체를 풀고 `_internal`과 `JY_File_Cleaner_v2.3.0.exe`를 같은 폴더에 둡니다. Python 런타임은 ZIP에 포함됩니다.
3. **설명서 및 안전 정보 → 표시 언어**에서 선택하고 저장한 뒤 앱을 다시 시작합니다. `--classic`으로 Tkinter를 열 수 있으며, 이 화면에도 언어 선택 항목이 있습니다. 기본값은 한국어이며 언어 사전을 읽을 수 없는 경우 한국어로 실행합니다.

## 검증 및 성능

Windows 10 Pro x64에서 동일한 NTFS 합성 파일 10만 개를 사용해 BUILD-22 한국어와 BUILD-23 영어 압축 해제본을 각 3회 측정했습니다. 전체 검색 완료 중앙값은 6.22 → 6.58초, 첫 결과 표시는 59.9 → 71.5ms였습니다. 결과 내 검색 중앙값은 시험한 4개 조건에서 모두 81ms 이하였습니다. Windows 11, Python이 없는 별도 PC, 필수 VC·WebView2 런타임 미설치 PC의 동작과 설치·복구, 실제 외장 파일시스템·클라우드 계정은 미검증입니다.

## 무결성과 라이선스

ZIP은 **26,929,663바이트**입니다. SHA-256 `292fadcfcfe04d8ee94fedf2074b2f21a1ead6a51817afe3e1e2720c7da7ae36`.

Copyright © 2026 JYrun. 제3자 구성은 각각의 라이선스를 따릅니다. 다운로드·설치 또는 실행하면 동봉 라이선스와 CPython Windows 추가 조건에 포함된 Microsoft Distributable Code 보호 조건에 동의하게 됩니다. 허용된 재배포 시 원문과 저작권·상표·특허·라이선스 고지를 유지하고 하위 사용자와 재배포자에게 동등한 보호 조건을 적용해야 합니다. [배포 안내](DISTRIBUTION.md), [제3자 고지](THIRD_PARTY_NOTICES.md), [CPython 동봉 원문](licenses/CPython-3.14.7/LICENSE.txt)을 확인하세요. ZIP 내부의 승인 대기 표시는 BUILD-23 패키징 시점 기록입니다. 현재 공개 상태는 GitHub Release 페이지에서 확인할 수 있습니다.

## 기능별 스크린샷

이미지를 선택하면 PNG 원본을 볼 수 있습니다.

| 통합 파일 검색 결과 | 확장자 통계·폴더 트리맵 |
| --- | --- |
| [![통합 파일 검색 결과](images/v2.3.0/02_file_search.png)](images/v2.3.0/02_file_search.png) | [![확장자 통계·폴더 트리맵](images/v2.3.0/03_storage_analysis.png)](images/v2.3.0/03_storage_analysis.png) |

| 중복 파일 검색 결과 | 유사 사진 대조 |
| --- | --- |
| [![중복 파일 검색 결과](images/v2.3.0/04_duplicate_files.png)](images/v2.3.0/04_duplicate_files.png) | [![유사 사진 대조](images/v2.3.0/05_similar_photos.png)](images/v2.3.0/05_similar_photos.png) |

| 다운로드 스마트 정리 | 파일 버전 계보·관련 문서 |
| --- | --- |
| [![다운로드 스마트 정리](images/v2.3.0/06_smart_downloads.png)](images/v2.3.0/06_smart_downloads.png) | [![파일 버전 계보·관련 문서](images/v2.3.0/07_file_versions.png)](images/v2.3.0/07_file_versions.png) |

| 안전 복사 사전 점검 | 보호 폴더·작업 이력 |
| --- | --- |
| [![안전 복사 사전 점검](images/v2.3.0/08_safe_copy.png)](images/v2.3.0/08_safe_copy.png) | [![보호 폴더·작업 이력](images/v2.3.0/09_file_protection.png)](images/v2.3.0/09_file_protection.png) |

안전 복사 이미지는 합성 파일을 로컬 NTFS에 복사하기 전의 사전 점검 결과입니다.
