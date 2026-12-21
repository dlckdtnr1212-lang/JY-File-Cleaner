# JY File Cleaner v2.5.0 실행 및 배포 안내

**v2.5.0 배포 안내**
Copyright (c) 2026 JYrun. 무료 개인·업무용.

## 실행 전 설치

1. Windows x64에 지원되는 최신 **Microsoft Visual C++ v14 Redistributable(x64)**가 필요합니다. 이미 설치되어 있으면 ZIP 압축 해제로 진행합니다. `VCRUNTIME140.dll` 또는 `VCRUNTIME140_1.dll` 오류가 표시되거나 창이 열리기 전에 종료되면 공식 설치 프로그램으로 설치 또는 복구한 뒤 다시 실행합니다. 이 런타임은 Tkinter 실행에도 필요합니다. [Microsoft 공식 x64 설치 파일](https://aka.ms/vc14/vc_redist.x64.exe) · [지원 버전 안내](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist/)
2. 8개 메뉴 화면에는 **Microsoft Edge WebView2 Evergreen Runtime**이 필요합니다. 미감지 안내에서 **예**를 선택하면 Microsoft 설치 페이지가 열립니다. 설치 후 앱을 다시 실행합니다. **아니오**를 선택하거나 `JY_File_Cleaner.exe --classic`을 실행하면 Tkinter 화면으로 시작합니다. [Microsoft Evergreen 다운로드](https://developer.microsoft.com/microsoft-edge/webview2/#download-section) · [Microsoft 런타임 안내](https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/distribution)
3. ZIP 전체를 쓰기 가능한 폴더에 풀고 `JY_File_Cleaner.exe`를 실행합니다. EXE와 `_internal` 폴더를 함께 둡니다. Python 런타임은 ZIP에 들어 있습니다.

## Windows CPython 배포 조건

Windows CPython 바이너리에 링크된 Microsoft Distributable Code에는 추가 조건이 적용됩니다. Microsoft의 저작권·상표·특허 고지를 유지해야 합니다. Microsoft가 제품을 제공하거나 승인한 것으로 보이게 하는 표시, Microsoft가 지원하는 플랫폼 범위를 벗어난 배포, 악성·기만·불법 프로그램에 포함하는 행위가 제한됩니다.

공개 배포 전에 배포 주체가 적용되는 Microsoft 약관과 권리 근거를 확정하고, 외부 최종 사용자와 재배포자가 Microsoft의 요구 수준 이상으로 코드를 보호하는 조건에 동의하도록 해야 합니다. v2.0 RELEASE-20에서 적용한 공개 고지와 재배포 조건을 유지합니다. [동봉 Windows CPython 원문](licenses/CPython-3.14.7/LICENSE.txt) · [Microsoft 재배포 조건](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files) · [구성별 고지](THIRD_PARTY_NOTICES.md)

## 시험 환경

Windows 10 Pro x64에서 VC x64와 WebView2가 설치된 상태를 시험했습니다. Windows 11, VC 런타임 미설치 PC, WebView2 런타임 미설치 PC, Python이 완전히 설치되지 않은 별도 PC는 실기기 검증 범위에 포함되지 않았습니다.

## 언어 선택

기본값은 한국어입니다. WebView2의 **설명서 및 안전 정보** 또는 Tkinter 상단에서 English를 선택하고 저장한 뒤 재시작합니다. 파일명·경로·기존 이력 원문과 Windows 자체 문구는 원래 언어로 표시될 수 있습니다.

## English setup and distribution

Windows x64 requires the Microsoft Visual C++ v14 Redistributable (x64) for both interfaces. The eight-menu interface also requires the Microsoft Edge WebView2 Evergreen Runtime. Use the official links above for installation or repair. Run `JY_File_Cleaner.exe --classic` to use Tkinter. The archive includes Python. Keep the executable and the `_internal` directory together.

Korean is the default. Select English in **Help & Safety** or in the Tkinter language control, save and restart. File and folder names, historical records, and Windows text may appear in their original language.

The bundled Windows CPython license includes conditions for Microsoft Distributable Code. Preserve the original notices and apply the existing downstream protection conditions for permitted redistribution. See the [bundled license](licenses/CPython-3.14.7/LICENSE.txt) and [third-party notices](THIRD_PARTY_NOTICES.md) for the applicable terms. Windows 11 and separate PCs without preinstalled runtime components are outside this candidate's device test coverage.

## 업데이트 / Updates

WebView2 화면은 시작을 지연시키지 않고 GitHub의 최신 정식 버전을 자동 확인합니다. **설명서 및 안전 정보**에서 수동으로 확인할 수도 있습니다. 공식 ZIP을 내려받아 SHA-256과 패키지 구조를 검증하며, 사용자 승인 후 설치합니다.

새 버전은 기존 설치 옆 새 전용 폴더에 풀립니다. 기존 설치 폴더를 보존합니다. 작업을 마치고 기존 앱을 정상 종료하면 새 버전이 실행됩니다. 같은 Windows 프로필의 언어·이력·보호 폴더·즐겨찾기는 승계됩니다. 새 폴더의 `JY_File_Cleaner.exe`로 바로가기를 직접 만드세요.

v2.4.0 이하를 먼저 종료한 후 v2.5.0을 실행하세요. 이전 버전에는 새 프로필 동시 실행 차단 장치가 없습니다. 이전 버전에서 처음 전환할 때는 공식 ZIP 전체를 새 폴더에 직접 푸세요. 자동 업데이트는 WebView2에서 제공하며, Tkinter(`--classic`)는 업데이트를 지원하지 않습니다.

The WebView2 app automatically checks GitHub for a newer stable release without blocking startup. You can also check manually in **Help & Safety**. The app downloads the official ZIP and validates its SHA-256 and package structure. Installation requires approval.

The new version is extracted into its own folder beside the current installation. The app preserves the existing folder. Finish your work and close it normally to start the new version. The Windows profile keeps your language, history, protected folders and favorites. Create a new shortcut to `JY_File_Cleaner.exe` in the new folder.

Close v2.4.0 or earlier before starting v2.5.0. Those versions lack the new shared-profile launch guard. Extract the full v2.5.0 ZIP yourself when upgrading from an older version. Automatic updates are available in WebView2. The Tkinter interface (`--classic`) does not support updates.
