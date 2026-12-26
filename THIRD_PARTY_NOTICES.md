# 제3자 소프트웨어 고지

JY File Cleaner v2.6.0 / Copyright (c) 2026 JYrun. 제3자 구성은 각 원문의 조건을 따릅니다.

| 실제 동봉 구성 | 원문 위치와 출처 |
| --- | --- |
| CPython 3.14.7 Windows x64 · Python DLL, 표준 라이브러리, 확장 모듈 | [Windows 설치본 종합 LICENSE](licenses/CPython-3.14.7/LICENSE.txt)에 PSF·역사적 조건, bzip2, libffi, Zstandard 및 Windows 추가 조건이 있습니다. [CPython Windows 배포](https://www.python.org/downloads/release/python-3147/) |
| Tcl/Tk 9.0.4, Tcl LibTomMath, 외부 zlib 1.3.2 및 CPython zlib-ng 빌드 구성 | [Tcl](licenses/CPython-3.14.7/Tcl-9.0.4/license.terms), [Tk](licenses/CPython-3.14.7/Tk-9.0.4/license.terms), [LibTomMath](licenses/CPython-3.14.7/LibTomMath/LICENSE), [zlib](licenses/CPython-3.14.7/zlib-1.3.2/LICENSE), [zlib-ng](licenses/CPython-3.14.7/zlib-ng-2.2.4/LICENSE.md). [CPython 빌드 선언](https://github.com/python/cpython/blob/v3.14.7/PCbuild/get_externals.bat) |
| OpenSSL 3.5.7 · libssl·libcrypto 및 CPython 확장 | [Apache-2.0 LICENSE](licenses/CPython-3.14.7/OpenSSL-3.5.7/LICENSE.txt), [업스트림 ACKNOWLEDGEMENTS](licenses/CPython-3.14.7/OpenSSL-3.5.7/ACKNOWLEDGEMENTS.md). 이 버전의 업스트림 릴리스 루트에는 별도 NOTICE가 없습니다. [OpenSSL 라이선스 안내](https://www.openssl-library.org/source/license/) |
| CPython의 mpdecimal, XZ/liblzma, Expat, Unicode 데이터, HACL* | [mpdecimal](licenses/CPython-3.14.7/mpdecimal-4.0.0/COPYRIGHT.txt), [XZ/liblzma](licenses/CPython-3.14.7/XZ-5.2.5/COPYING), [Expat](licenses/CPython-3.14.7/Expat/COPYING), [Unicode](licenses/CPython-3.14.7/Unicode/LICENSE.txt), [HACL*](licenses/CPython-3.14.7/HACL/LICENSE.txt), [표준 라이브러리 구성별 추가 고지](licenses/CPython-3.14.7/INCORPORATED-NOTICES.rst). [CPython 공식 라이선스](https://docs.python.org/release/3.14.7/license.html) |
| SQLite 3.50.4 · sqlite3.dll | SQLite는 퍼블릭 도메인입니다. CPython 어댑터에는 Windows CPython 고지가 적용됩니다. [SQLite 공식 안내](https://www.sqlite.org/copyright.html) |
| Microsoft WebView2 SDK 1.0.3856.49 · Core·WinForms 및 x64/x86/ARM64 Loader | 공식 NuGet의 [LICENSE](licenses/WebView2-SDK-1.0.3856.49/LICENSE.txt) 및 [NOTICE](licenses/WebView2-SDK-1.0.3856.49/NOTICE.txt). [Microsoft 공식 NuGet 패키지](https://www.nuget.org/packages/Microsoft.Web.WebView2/1.0.3856.49) |
| pywebview 6.2.1 · PYZ·JS·WebBrowserInterop DLL·Android JAR | [BSD 원문](licenses/pywebview-6.2.1/LICENSE). 동봉 domJSON 0.1.2의 헤더는 Copyright (c) 2013 Alex Zaslavsky이며 [업스트림 MIT 원문](licenses/domJSON/LICENSE.md)은 2014년 고지입니다. 두 고지를 함께 보존합니다. [pywebview wheel](https://pypi.org/project/pywebview/6.2.1/) · [domJSON 업스트림](https://github.com/azaslavsky/domJSON) |
| pythonnet 3.2.1, clr-loader 0.3.1 · PYZ 및 CLR 브리지 DLL | pythonnet [LICENSE](licenses/pythonnet-3.2.1/LICENSE)·[AUTHORS](licenses/pythonnet-3.2.1/AUTHORS.md), [clr-loader LICENSE](licenses/clr_loader-0.3.1/LICENSE). [pythonnet wheel](https://pypi.org/project/pythonnet/3.2.1/) · [clr-loader wheel](https://pypi.org/project/clr-loader/0.3.1/) |
| Pillow 12.3.0 Windows wheel · PIL 및 코덱 | [wheel 전체 LICENSE](licenses/pillow-12.3.0/LICENSE)에는 IJG·FreeType·Little CMS·OpenJPEG·libtiff·WebP·AVIF 등 구성의 고지가 있습니다. AVIF 인코더의 [libaom LICENSE](licenses/pillow-12.3.0/libaom-3.14.1/LICENSE)와 [PATENTS](licenses/pillow-12.3.0/libaom-3.14.1/PATENTS)도 동봉합니다. [Pillow wheel](https://pypi.org/project/Pillow/12.3.0/) · [Windows 빌드 선언](https://github.com/python-pillow/Pillow/blob/12.3.0/winbuild/build_prepare.py) |
| ttkbootstrap 2.2.7 및 Bootstrap Icons | [ttkbootstrap 원문](licenses/ttkbootstrap-2.2.7/LICENSE) 및 [Bootstrap Icons 원문](licenses/ttkbootstrap-2.2.7/BOOTSTRAP-ICONS-LICENSE). [ttkbootstrap wheel](https://pypi.org/project/ttkbootstrap/2.2.7/) |
| CFFI 2.1.1, pycparser 3.12, Bottle 0.13.4, proxy-tools 0.1.0 | [CFFI](licenses/cffi-2.1.1/LICENSE), [pycparser](licenses/pycparser-3.12/LICENSE), [Bottle](licenses/bottle-0.13.4/LICENSE), [proxy-tools BSD](licenses/proxy-tools-0.1.0/LICENSE.txt). proxy-tools의 별도 PyPI 라이선스 표기는 실제 코드에서 참조하는 원문과 다릅니다. [proxy-tools 소스 기준 원문](https://github.com/jtushman/proxy_tools/blob/ccd35a569b95bec271a59890780c7821756c548a/LICENSE.txt) |
| packaging 26.3, tomli 2.5.0, defusedxml 0.7.1, typing_extensions 4.16.0 | packaging [LICENSE](licenses/packaging-26.3/LICENSE)·[APACHE](licenses/packaging-26.3/LICENSE.APACHE)·[BSD](licenses/packaging-26.3/LICENSE.BSD), [tomli](licenses/tomli-2.5.0/LICENSE), [defusedxml](licenses/defusedxml-0.7.1/LICENSE), [typing_extensions](licenses/typing_extensions-4.16.0/LICENSE). |
| setuptools 84.0.0 및 PYZ의 backports.tarfile, jaraco.context·functools·text, more-itertools, packaging, wheel | [setuptools LICENSE](licenses/setuptools-84.0.0/LICENSE), [config NOTICE](licenses/setuptools-84.0.0/NOTICE), [검증기 NOTICE](licenses/setuptools-84.0.0/_validate_pyproject/NOTICE) 및 [실제 동봉 벤더 원문](licenses/setuptools-84.0.0/vendored/). [setuptools wheel](https://pypi.org/project/setuptools/84.0.0/) |
| pypdf 7.4.2 · PDF 처리 | [BSD-3-Clause 원문](licenses/pypdf-7.4.2/LICENSE). Copyright (c) 2006–2008 Mathieu Fenniak, 일부 기여 Copyright (c) 2007 Ashish Kulkarni 및 Copyright (c) 2014 Steve Witham. [공식 7.4.2 LICENSE](https://github.com/py-pdf/pypdf/blob/7.4.2/LICENSE) |
| cryptography 51.0.1 · PDF 암호 백엔드 및 Rust 확장 | [Apache-2.0 또는 BSD-3-Clause 원문](licenses/cryptography-51.0.1/licenses/)과 [wheel SBOM](licenses/cryptography-51.0.1/sboms/). Rust 의존성의 원문은 [cryptography-rust](licenses/cryptography-rust/), Rust 표준 라이브러리 고지는 [Rust-stdlib](licenses/Rust-stdlib/)에 있습니다. [공식 PyCA LICENSE](https://github.com/pyca/cryptography/blob/51.0.1/LICENSE) |
| OpenSSL 4.1.1 · cryptography 확장에 정적 포함 | [Apache-2.0 원문](licenses/OpenSSL-4.1.1/LICENSE.txt) 및 [ACKNOWLEDGEMENTS](licenses/OpenSSL-4.1.1/ACKNOWLEDGEMENTS.md). CPython의 OpenSSL 3.5.7 DLL에는 위 별도 고지가 적용됩니다. [공식 OpenSSL 원문](https://github.com/openssl/openssl/blob/openssl-4.1.1/LICENSE.txt) |
| PyInstaller 6.22.3 · 부트로더·실행 지원 코드 | [동봉 COPYING](licenses/PyInstaller-6.22.3/COPYING.txt) 및 [공식 배포 예외](https://pyinstaller.org/en/v6.22.3/license.html). |

This software is based in part on the work of the Independent JPEG Group.

Portions of this software are copyright © The FreeType Project (www.freetype.org). All rights reserved.

Windows CPython의 배포 조건과 런타임 설치 안내는 [DISTRIBUTION.md](DISTRIBUTION.md)에 있습니다.

v2.6.0은 정식 v2.5.1에서 검증한 pywebview의 `customize.js` 수정본을 사용합니다. MSHTML 전용 자산을 제외한 경우에도 창 설정이 브리지 초기화 뒤에 적용됩니다.

## English notice

This distribution retains the original third-party license and notice files. The component list above identifies bundled packages and separately installed runtimes. Refer to [distribution instructions](DISTRIBUTION.md) and the [bundled Windows CPython license](licenses/CPython-3.14.7/LICENSE.txt) for the applicable conditions.
