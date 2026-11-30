# Boone — سیستەمێکی دروستکردنی ئەپی iOS

> **ئەپی iOS لەسەر Mac ـی هەور دروست بکە. پێویست بە Mac ناکات. IPA ـەکە خۆت واژۆ بکە.**

Boone ڕیپۆیەکی گشتی GitHub دەکاتە کارگەی دروستکردنی ئەپی iOS. GitHub
Mac ـێکی ڕاستی بۆ ماوەی یەک job ئامادە دەکات، Xcode 26 بەکاردەهێنێت،
ئەپەکە دروست دەکات و فایلێکی `.ipa` پێت دەدات کە لە مۆبایلەکەتەوە
دایبەزێنیت. پێویست ناکات Mac بکڕیت، بیپارێزیت یان پارەی بۆ بدەیت —
لە ڕیپۆی گشتیدا خولەکەکانی macOS بەخۆڕاییە.

ئەمە تەنها یەک ئەپ نییە، سیستەمێکە:

- ئەپێکی SwiftUI ـی تەواو (`BooneApp`) بە شێوازی MVVM و لەگەڵ unit tests،
- یەک workflow کە بۆ **هەر** ئەپێک کە لە `apps/registry.json` تۆمارکراوە
  build دەکات — زیادکردنی ئەپ هەرگیز پێویستی بە دەستکاری YAML نییە،
- مامەڵەکردنی یاسایی لەگەڵ سۆرس: گشتی، پشکنینی مۆڵەتنامە، و دیاریکردنی
  commit ـێکی دیاریکراو،
- patch ـی ژمارەکراو، بۆ ئەوەی گۆڕانکارییەکانت بخوێنرێنەوە و بەدەست
  نەگۆڕدرێن،
- گۆڕینی bundle identifier دوای هێنانی سۆرس و **پشکنینەوەی** دوای archive،
- `provenance`: فایلێکی manifest کە تۆمار دەکات ئەم IPA لە کوێوە هاتووە،
- واژۆکردن تەنها لە GitHub Secrets ـەوە، هەرگیز لە فایلێکی ناو ڕیپۆوە نا.

## چۆن کار دەکات

```
push بۆ main، Run workflow، یان workflow ـێکی تر بە workflow_call
  └─ preflight   (ubuntu-latest): ئەپەکە لە registry دەناسرێت، runner و
  │              project و scheme و bundle id و ناوی IPA دیاری دەکرێن
  └─ GitHub runner ـێکی macOS 26 دەکاتەوە (Apple Silicon، Xcode 26.x)
       ├─ validate:  پشکنینی ڕیپۆ → build لە Simulator → unit tests
       │             (هیچ secret ـێک نییە: بۆ fork ـەکان سەلامەتە)
       ├─ test:      unit tests لە simulator ـێکدا، لە job ـێکی جیاواز
       └─ package:   سۆرسی پینکراو دەهێنێت → patch ـەکان دەخاتە سەر
                     → bundle id دەگۆڕێت → archive
                     ├─ IPA ـی بێ واژۆ   (بنەڕەت، بێ هەژماری Apple)
                     ├─ IPA ـی واژۆکراو  (تەنها ئەگەر داوای بکەیت و secret ـەکان هەبن)
                     └─ provenance + artifact (ڕۆژی ماوەکەی خۆت دیاری دەکەیت)
```

`preflight` لەسەر Linux ڕادەوەستێت و هیچ خولەکێکی macOS بەفیڕۆ نادات.
هەموو job ـەکانی macOS لەسەر ئەو runner ـە دەڕۆن کە registry دیاری دەکات.

## چی پێویستە

| پێویستی | تێبینی |
| --- | --- |
| هەژماری GitHub و ئەم ڕیپۆیە | ڕیپۆی **گشتی** = runner ـی macOS بەخۆڕایی و بێ سنوور |
| سۆرسی ئەپەکە | ئەم سیستەمە لە سۆرسەوە کار دەکات — سنوورەکان ببینە |
| Apple Developer Program (٩٩ دۆلار/ساڵ) | تەنها بۆ IPA ـی **واژۆکراو** (دامەزراندن لەسەر ئایفۆن، TestFlight، App Store). بۆ build ـی بێ واژۆ پێویست نییە |
| certificate + provisioning profile | تەنها بۆ ڕێگەی واژۆکراو؛ وەک GitHub Secrets هەڵدەگیرێت |

بەبێ Mac. بەبێ CI ـی پارەدار. بەبێ secrets لە چاتدا.

## دەستپێکردنی خێرا — لە ئایفۆنەوە

1. ڕیپۆکە لە Safari لەسەر ئایفۆنەکەت بکەرەوە.
2. **Actions** دابگرە (لەوانەیە پێویستت بە **aA → Request Desktop Website** بێت).
3. **iOS Build** → **Run workflow** دابگرە.
   - `app`: `boone`
   - `lane`: `build`  (یۆ `test-only` بۆ تەنها پشکنین، یان `package-only` بۆ تەنها IPA)
   - `build_unsigned`: `true`
   - `build_signed`: `false` — مەگەر secrets ـەکانی واژۆت دانابێت.
   - `retention_days`: `30`  (١ بۆ ٩٠)
4. **Run workflow** دابگرە، پاشان run ـە نوێیەکە بکەرەوە و چاوەڕێ بە
   job ـەکان سەوز بن. Run ـێکی سارد نزیکەی ١٠–٢٠ خولەک دەخایەنێت.
5. لە خوارەوەی لاپەڕەی run ـەکە بڕۆ بۆ **Artifacts** و
   `BooneApp-unsigned.ipa` دابگرە (Safari دەینێرێت بۆ Files).

### lane چی دەکات

| lane | validate | test | package | کەی بەکاردهێت |
| --- | --- | --- | --- | --- |
| `build` (بنەڕەت) | بەڵێ | بەڵێ | بەڵێ | هەموو شتێک |
| `test-only` | بەڵێ | بەڵێ | نەخێر | خێراترین نیشانەی ئەوەی کۆدەکە کۆمپایل دەبێت |
| `package-only` | بەڵێ (بێ simulator) | نەخێر | بەڵێ | کاتێک تەنها IPA دەوێت |

## IPA ـەکە لە کوێیە

Artifact لەسەر هەر run ـێک هەڵدەگیرێت، نەک لەسەر release:

**Actions → iOS Build → ئەو run ـە → Artifacts → `BooneApp-unsigned.ipa`**

ماوەی مانەوەی بە `retention_days` دیاری دەکرێت (بنەڕەت ٣٠ ڕۆژ، زۆرترین ٩٠).
هەروەها `provenance-boone` هەیە: manifest ـێک بە ناوی schema
`boone.provenance/1` کە commit، ناوی IPA، قەبارە، SHA-256 و patch ـەکان
تۆمار دەکات. ئەگەر artifact نەبوو، job ـەکە پێش upload شکست هێناوە —
ئەو step ـەی سوور بخوێنەوە؛ مەزانە کە فایلەکە تەنها “شاراوەتەوە”. workflow
و `build-ipa.sh` هەردووکیان بە ڕوونی شکست دەهێنن، هەرگیز بێ فایل سەرکەوتن
ڕانادەگەیەنن.

## بێ واژۆ و واژۆکراو

| | IPA ـی بێ واژۆ | IPA ـی واژۆکراو |
| --- | --- | --- |
| پێویستی بە هەژماری Apple | نەخێر | بەڵێ (Developer Program) |
| بە شێوەی بنەڕەتی دروست دەبێت | بەڵێ | تەنها ئەگەر `build_signed: true` بێت و هەموو secret ـەکان هەبن |
| ڕاستەوخۆ لەسەر ئایفۆن دادەمەزرێت | **نەخێر** | بەڵێ، ئەگەر profile ـەکە ئەو ئامێرە بگرێتەوە |
| بۆ چی باشە | ئەرشیف، پشکنین، واژۆکردنی خۆت، ئامرازی sideload | TestFlight، Ad Hoc، App Store |

IPA ـی بێ واژۆ ئەپێکی تەواوە — تەنها واژۆ نەکراوە، بۆیە iOS ڕێگری لە
دامەزراندنی دەکات. **Boone بەبێ certificate ـەکەت ناتوانێت بیواژۆ بکات.**
خۆت بیواژۆ بکە (Sideloadly، Xcode لەسەر Mac ـێکی قەرزکراو، یان خزمەتگوزارییەک
کە متمانەی پێت هەیە)، پاشان دایبمەزرێنە.

## ئەپێکی نوێ زیاد بکە

ڕێنمایی تەواو: [`docs/ADD-NEW-APP.md`](docs/ADD-NEW-APP.md). بە کورتی:

```bash
./scripts/add-app.sh notesapp "Notes App" \
  --source-url https://github.com/example/notesapp \
  --source-ref 3f9a2c1d4b5e6f708192a3b4c5d6e7f8091a2b3c
./scripts/fetch-source.sh --app notesapp
```

یەکەم فەرمان: slug پشکنین دەکات، ناوی دووبارە ڕەت دەکاتەوە،
`apps/notesapp/` دروست دەکات و تەنها یەک تۆمار لە `apps/registry.json` زیاد
دەکات. دووەم فەرمان سۆرسەکە دەهێنێت **دوای پشکنینی مۆڵەتنامەکەی**. پاشان
`project` و `scheme` لە registry دابنێ و `status` بکە `active`، و workflow بە
`app: notesapp` بەڕێوە ببە. ئەپی Boone بەبێ گۆڕان بەردەوام build دەبێت.

### registry تک بەسەرچاوەی ڕاستییە

`apps/registry.json` (وەشانی ٣) هەموو ئەو زانیارییانەی تێدایە کە pipeline
پێویستی پێیە، بە شێوەی گرووپکراو:

| بەش | ناوەڕۆک |
| --- | --- |
| سەرەکی | `slug`، `name`، `status`، `build_type` (`xcode`، `spm`، `cocoapods`، `flutter`، `godot`، `unity`) |
| `source` | `mode` (`local`/`remote`)، `url`، `ref`، `ref_type`، `licence`، `licence_status`، `licence_sha256`، `submodules`، `lfs` |
| `toolchain` | `xcode_major`، `runner`، `engine_version`، `project`، `workspace`، `scheme`، `configuration`، `min_ios`، `dependency_install`، `export_preset` |
| `identity` | `bundle_id_original`، `bundle_id`، `entitlements`، `url_schemes` |
| `patches` / `assets` | لیستی patch ـەکان، و ئەو asset ـانەی دەبێت هەبن |
| `signing` | `mode`، `export_method`، `secret_set` |
| `output` | `ipa_name` |
| `build_settings` / `permitted_overrides` | ڕێکخستنەکانی xcodebuild و ئەوەی ڕێگەپێدراوە بگۆڕدرێت |

`source` و `toolchain` و هتد لە وەشانی ٢ بە شێوەی flat بوون؛
`scripts/registry_lib.py` هەردوو شێوازە دەخوێنێتەوە، بۆیە تۆمارە کۆنەکان
بەردەوام کار دەکەن.

هۆکاری ئەمە: دوو کۆپی لە هەمان زانیاری لە یەک دوور دەکەونەوە — و کاتێک دوور
دەکەونەوە، build ئەو کۆدە دروست دەکات کە کەس پشکنینی نەکردووە.

## دیاریکردنی وەشان (pin)

ناوی branch وەشان نییە: `main` دەجووڵێت و ئینجا build ـێک بڵاودەکرێتەوە کە
پشکنینی نەکردووە. tag یان باشتر commit ـێکی ٤٠ پیت دیاری بکە:

```json
"ref": "3f9a2c1d4b5e6f708192a3b4c5d6e7f8091a2b3c"
```

ئەگەر pin ـێکی ٤٠ پیت بگۆڕێت بۆ commit ـێکی تر (force-push لە upstream)،
`fetch-source.sh` build ـەکە شکست دەهێنێت، نەک بە نهێنی کۆدێکی تر build بکات.

بۆ گۆڕینی pin بە ئاگاداری: **Actions → Fetch source** لەگەڵ slug و ref ـی نوێ
و `update_pin: true`. سۆرسەکە دەهێنێت، مۆڵەتنامە دووبارە پشکنین دەکات و
**pull request** ـێک دەکاتەوە. هەرگیز بۆ main push ناکات و هەرگیز سۆرسی
پشکنیننەکراو build ناکات.

## گۆڕانکاری زیاد بکە (patch)

ڕێنمایی تەواو: [`docs/PATCHES.md`](docs/PATCHES.md).

patch لە `apps/<slug>/patches/` دانرێت بە ناوی `001-name.patch`،
`002-name.patch` — و بە ڕیزی ژمارە پێش هەر build ـێک دەخرێنە سەر:

```bash
./scripts/apply-patches.sh --app notesapp --check   # تەنها پشکنین
./scripts/apply-patches.sh --app notesapp           # خستنە سەر
./scripts/apply-patches.sh --app notesapp --reverse # گەڕاندنەوە
./scripts/apply-patches.sh --app notesapp --list    # لیست + SHA-256
```

ژمارەکردن دەبێت لە 001 دەست پێبکات و بێ بۆشایی بێت، و لیستی فایلەکان دەبێت
لەگەڵ `"patches"` لە registry بگونجێت. یەکەم شکست build ڕادەگرێت و ناوی patch
ـەکە دەنووسێت — هیچ conflict ـێک پشتگوێ ناخرێت و هیچ patch ـێک دوو جار
ناخرێتە سەر.

## ئەنجێن (engines)

| `build_type` | دۆخ |
| --- | --- |
| `xcode` | **پڕۆڤکراوە** — run #14 ئەم IPA ـەی دروستکرد |
| `spm`، `cocoapods`، `flutter`، `godot` | جێبەجێکراوە، هێشتا بە run نەسەلمێنراوە |
| `unity` | **تاقیکاری — بە ئاشکرا ڕەت دەکاتەوە** |
| `unreal` | **لادراوە** (داوای license و account دەکات) |

وردەکاری: [`docs/ENGINES.md`](docs/ENGINES.md).

## پشکنین (validation)

```bash
./scripts/validate.sh   # پشکنینی ڕیپۆ و workflow
./scripts/run-tests.sh  # unit tests (لە macOS و Linux دەڕوات)
```

پشکنین دەکات: پێکهاتەی ڕیپۆ، shell syntax (`bash -n`)، JSON، schema ـی
registry، YAML و پێکهاتەی workflow (job ـەکان، `workflow_call`، `lane`،
`retention_days`، مۆڵەتەکان، gating)، plist، پڕۆژەی Xcode، ناوی patch ـەکان، و
گەڕان بۆ secrets ـی نووسراو. پێویستی بە secret و Xcode نییە، و بۆ هەر پشکنینێک
`PASS` / `FAIL` / `SKIP` دەنووسێت — ئەو پشکنینەی نەکراوە `SKIP` ـە، هەرگیز
`PASS` نییە. وەک یەکەم step لە job ـەکانی workflow ـەکەش کار دەکات.

## واژۆکردن (ئیختیاری)

وردەکاری: [`docs/SIGNING.md`](docs/SIGNING.md). لە ڕیپۆکەدا:
**Settings → Secrets and variables → Actions → New repository secret**:

| Secret | بەها |
| --- | --- |
| `CERT_P12_BASE64` | `base64 -i YourDistribution.p12` (certificate لەگەڵ private key) |
| `CERT_PASSWORD` | ئەو وشەی نهێنییەی لە کاتی export ـی .p12 دانرا |
| `PROVISIONING_PROFILE_BASE64` | `base64 -i YourProfile.mobileprovision` |
| `TEAM_ID` | Team ID ـی Apple Developer ـەکەت |
| `BUNDLE_ID` | bundle ID ـی ئەپەکە، بۆ نموونە `com.boone.app` |
| `PROFILE_NAME` | (ئیختیاری) ناوی profile ـەکە |

ئەگەر چەند ئەپت هەبوو، دەتوانیت ناوی سێت دیاری بکەیت: `secret_set` لە
تۆمارەکەدا، و secret ـەکان بە پێشگری ناوی سێت (`NOTESAPP_CERT_P12_BASE64`، …).
ئەگەر سێتی تایبەت نەدۆزرایەوە، سیستەم دەگەڕێتەوە بۆ ناوە گشتییەکان.

- Secrets تەنها لەناو runner ـەکەدا دەخوێنرێنەوە، لە `$RUNNER_TEMP` decode
  دەکرێن و لە کۆتایی job ـەکەدا دەسڕدرێنەوە.
- ئەگەر هەر secret ـێک نەبێت، کاری واژۆکراو **دەستبەجێ بە پەیامێکی ڕوون
  شکست دەهێنێت** — هەرگیز لە نیوەدا بە هەڵەی keychain ناوەستێت.
- کاری واژۆکراو هەرگیز لەسەر pull request ڕوو نادات، بۆیە fork ناتوانێت
  بگاتە materiel ـی واژۆکردن.
- هەرگیز certificate، وشەی نهێنی یان token لە چات، issue، یان فایلدا مەنێرە.
  ئەگەر دزەی کرد، لە Apple Developer بیسڕەوە و بیگۆڕە.

## نەهێشتنی پارەی چاوەڕواننەکراو

- **ڕیپۆکە گشتی بهێڵەوە.** Runner ـە ستانداردەکانی GitHub — لەوانەش
  `macos-26` و `macos-26-intel` — لە ڕیپۆی گشتیدا بەخۆڕایی و بێ سنوورن.
  لە ڕیپۆی تایبەتدا هەمان خولەکی macOS پارەی لەسەرە (نزیکەی ١٠ ئەوەندەی Linux).
- **بۆ `macos-26-large` / `-xlarge` مەگۆڕە.** ئەوانە runner ـی *گەورە* ن و
  تەنانەت لە ڕیپۆی گشتیدا پارەی لەسەرە. registry تەنها `macos-26`،
  `macos-26-intel`، `macos-15` و `macos-15-intel` قبووڵ دەکات.
- **هیچ خزمەتگوزارییەکی پارەدار نییە.** تەنها پارەی ئیختیاری لە هەموو
  سیستەمەکەدا Apple Developer Program ـە، ئەویش تەنها ئەگەر IPA ـی واژۆکراوت
  دەوێت.
- **Artifact بەپێی `retention_days` دەسڕدرێتەوە** (بنەڕەت ٣٠ ڕۆژ)، بۆیە
  storage بە نهێنی کۆ نابێتەوە.
- ئەگەر ڕیپۆکەت تایبەت کرد، **Settings → Billing** بپشکنە.

## سنوورەکان — پێش پلان دانان بیانخوێنەوە

1. **ئەپی داخراوی App Store لە IPA ـوە بە تەواوی دروست ناکرێتەوە.** IPA
   کۆدی کۆمپایلکراو و encrypted ـی تێدایە، سۆرس و کۆمێنت و پێکهاتەی SwiftUI
   تێدا نییە. ئەم سیستەمە لە سۆرسەوە کار دەکات — ئەپی open-source، ئەپی خۆت،
   یان ئەپێکی نوێ کە بەپێی ڕەفتاری ئەپێکی تر نووسراوە.
2. **IPA ـی بێ واژۆ بە خۆی نادامەزرێت.** دەبێت بە certificate و provisioning
   profile بیواژۆکەیت.
3. **بەبێ Mac ناتوانیت لە Simulator ـدا کلیک بکەیت.** pipeline build دەکات و
   unit tests لە simulator بەڕێوە دەبات، بەڵام GUI ـی Simulator نییە.
4. **یاساکانی Apple دەگۆڕێن.** Xcode 26 / iOS 26 SDK لە ٢٨ـی نیسانی ٢٠٢٦ ـەوە
   بۆ App Store Connect پێویستە؛ iOS 27 SDK بۆ نیسانی ٢٠٢٧ ڕاگەیەندراوە. وەشانی
   major لە یەک شوێن دیاریکراوە (`XCODE_MAJOR: '26'`) و وەشانی ورد لە هەر log
   ـێکدا دەنووسرێت، بۆیە گۆڕان یەک دێڕە.
5. **توانای macOS ـی GitHub بێ سنوور نییە.** Job لەوانەیە چاوەڕێ بکات و دواتر
   بێ ئەوەی دەست پێبکات هەڵوەشێنرێتەوە (*"The job was not acquired by Runner of
   type hosted"*). ئەمە کێشەی توانایە، نەک کێشەی ڕیپۆ: job ـەکە دووبارە بکەرەوە.
   هەروەها لە کاتی داخراوی جێگا، سیستەم لەسەر `macos-26-intel` دەڕوات.
6. **یەک ناسنامەی واژۆکردن بۆ هەر ڕیپۆیەک.** ئەپی دووەم پێویستی بە profile ـی
   خۆی بۆ bundle ID ـی خۆی هەیە، لە هەمان secret ـەکان یان لە سێتێکی جیاواز
   دابنرێت.

## هەڵە باوەکان

| ئەوەی دەبینیت | هۆکار | چارەسەر |
| --- | --- | --- |
| Job هەڵوەشێنرایەوە، هیچ step ـێک نەڕۆیشت، *"not acquired by Runner of type hosted"* | GitHub توانای macOS ـی نەبوو | Job ـەکە دووبارە بکەرەوە؛ هیچ شتێک build نەکراوە |
| *"App 'x' is not in apps/registry.json"* | هەڵەی ناوی slug، یان ئەپەکە تۆمار نەکراوە | `./scripts/add-app.sh` بەکاربهێنە، یان `app:` ڕاست بکەرەوە |
| *"has no project/scheme yet"* | تۆمارکراوە بەڵام تەواو نەکراوە | `project`، `scheme` و `status: active` دابنێ |
| *"no licence file found"* | سۆرسەکە مۆڵەتنامەی نییە | build ناکرێت: لە نووسەر بپرسە، یان پڕۆژەیەکی تر هەڵبژێرە |
| *"detected GPL-3.0 ..."* | مۆڵەتنامەی copyleft | بۆ App Store نابێت؛ پڕۆژەیەکی permissive هەڵبژێرە |
| *"upstream licence changed"* | pin ـەکە گۆڕاوە بۆ commit ـێکی مۆڵەتنامەی تر | مۆڵەتنامە نوێیەکە بخوێنەوە، پاشان بە `--allow-licence` |
| *"pin mismatch"* | pin ـێکی ٤٠ پیت چیتر هەمان commit نییە | لێکۆڵینەوە لە گۆڕانی upstream بکە؛ دەوری مەدە |
| *"patch ... failed to apply"* | سۆرسی پینکراو گۆڕاوە، یان patch دەستکاری کراوە | سۆرس دووبارە بهێنە، patch ڕاست بکەرەوە، ژمارەکەی بەرز بکەرەوە |
| *"No codesigning identity found"* | `.p12` private key ـی نییە، یان certificate بەسەرچووە | .p12 لەگەڵ key دووبارە export بکە؛ بەسەرچوون بپشکنە |
| *"build_signed was requested but signing secrets are missing"* | هەموو secret ـەکان دانەنراوە | بیان دانێ (docs/SIGNING.md) یان `build_signed: false` |
| *"Nothing to build: build_unsigned and build_signed are both false"* | هەردوو کردار ناچالاککراون | یەکێکیان `true` بکە |

## مۆڵەتنامە

هیچ فایلێکی مۆڵەتنامە لەم ڕیپۆیەدا نییە؛ هەموو مافەکان بۆ نووسەر پارێزراون
هەتا یەکێک زیاد بکرێت. ئەگەر ڕیپۆکە بڵاودەکەیتەوە بۆ بەکارهێنانی تر،
مۆڵەتنامەیەک زیاد بکە (MIT یان Apache-2.0 گونجاون) — و سەرنج بدە کە
مۆڵەتنامەی *ئەپێک کە دروستی دەکەیت* ئەوەیە کە سۆرسەکەی دەینووسێت، و
`fetch-source.sh` ئەوەی لە `apps/<slug>/SOURCE.md` تۆمار دەکات.
