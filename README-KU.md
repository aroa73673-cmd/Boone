# Boone — بنەمای دروستکردنی ئەپی iOS

> **ئەپی iOS لەسەر Mac ـی هەور دروست بکە. بەبێ ئەوەی Mac ـت هەبێت. IPA ـەکە خۆت واژۆ بکە.**

Boone سیستەمێکی دووبارەبەکارهاتووە بۆ ئامادەکردنی سۆرسی ئەپی iOS و
دروستکردنی IPA بە **GitHub Actions** — Mac ـێکی ڕاستی لە هەور، تەنها
بۆ ماوەی یەک build، بەبێ ئەوەی بیکڕیت، بیپارێزیت یان پارەی بۆ بدەیت
(لە ڕیپۆی گشتیدا بەخۆڕاییە).

ئەمە تەنها بۆ یەک ئەپ نییە. سیستەمێکە:

- ئەپێکی SwiftUI ـی تەواو (`BooneApp`) بە شێوازی MVVM،
- یەک workflow (`.github/workflows/ios-build.yml`) کە بۆ **هەر**
  ئەپێک لە `apps/` پشکنین، تاقیکردنەوە، archive و IPA دروست دەکات،
- سکریپتەکان Xcode هەڵدەبژێرن، build دەکەن، واژۆ دەکەن و IPA
  دەردەچن — بە هەڵەی ڕوون،
- واژۆکردن تەنها لە GitHub Secrets ـەوە دێت، هەرگیز لە فایل، چات،
  یان ڕیپۆوە نا.

## چۆن کار دەکات

```
push بۆ main (یان Run workflow)
  └─ GitHub Mac ـێکی macOS 26 دەکاتەوە (Apple Silicon، Xcode 26)
       ├─ 1. پشکنین: build + unit tests لە Simulator، بەبێ واژۆ
       ├─ 2. archive: xcodebuild archive، CODE_SIGNING_ALLOWED=NO
       ├─ 3a. IPA ـی بێ واژۆ: .app ـەکە دەخرێتە Payload/ → BooneApp-unsigned.ipa
       └─ 3b. IPA ـی واژۆکراو (تەنها ئەگەر هەموو secrets ـەکان هەبن):
              keychain ـی کاتی + .p12 + provisioning profile
              → xcodebuild -exportArchive → BooneApp-signed.ipa
  └─ هەردوو IPA وەک artifact هەڵدەگیرێن، لە run ـەکە دایانبەزێنە
```

**IPA ـی بێ واژۆ** بە خۆی نادامەزرێت — دەبێت خۆت بە واژۆی خۆت
لەسەر ئایفۆنەکەت بیواژۆ بکەیت. **IPA ـی واژۆکراو** تەنها کاتێک
دروست دەبێت کە secrets ـەکانی واژۆکردنت لە ڕیپۆکەدا دانابێت.

## چی پێویستە

| پێویستی | تێبینی |
| --- | --- |
| ئەکاونتی GitHub + ئەم ڕیپۆیە | ڕیپۆی گشتی = خولەکی Mac بەخۆڕایی |
| سۆرسی ئەپەکە | **ئەم سیستەمە لە سۆرسەوە کار دەکات.** سنوورەکان ببینە |
| Apple Developer Program ($99/ساڵ) | تەنها بۆ دابەشکردنی واژۆکراو / App Store. بۆ build ـی بێ واژۆ پێویست نییە |
| واژۆی خۆت (certificate + provisioning profile) | تەنها بۆ ڕێگەی واژۆکراو؛ وەک GitHub Secrets هەڵدەگیرێت، هەرگیز لە ڕیپۆدا نا |

بەبێ Mac. بەبێ خزمەتگوزاری CI ـی پارەدار. بەبێ secrets لە چاتدا.

## دەستپێکردنی خێرا

1. ئەم ڕیپۆیە push بکە بۆ GitHub.
2. **Actions** بکەرەوە → **iOS Build** → **Run workflow**.
   - `app`: `boone`
   - `build_unsigned`: `true`
   - `build_signed`: `false` — مەگەر secrets ـەکانی واژۆ دابنرابن.
3. چاوەڕێ بە. Artifact دابەزێنە:
   - `BooneApp-unsigned.ipa` — خۆت بیواژۆ بکە، دواتر دایبمەزرێنە.
   - `BooneApp-signed.ipa` — تەنها ئەگەر secrets دانرابن.

هەر push ـێک بۆ `main` و هەر pull request ـێک کاری **پشکنین**
(simulator build + unit tests، بەبێ واژۆ) بەڕێوە دەبات.

## ئەپێکی خۆت زیاد بکە

بڕوانە [`docs/ADD-NEW-APP.md`](docs/ADD-NEW-APP.md). بە کورتی:

```bash
./scripts/add-app.sh MyCoolApp com.example.mycoolapp
```

ئەمە `apps/mycoolapp/` دروست دەکات (سکێلێتی سۆرس + `build.json`)
و لە `apps/registry.json` تۆماری دەکات. دواتر پڕۆژەی Xcode ـەکەی
زیاد بکە (یان `build.json` بۆ پڕۆژەی ئامادەکراو ئاماژە پێبکە)،
push بکە، و workflow بە `app: mycoolapp` بەڕێوە ببە. ئەپی Boone
بەبێ گۆڕان بەردەوام build دەبێت.

## Secrets ـەکانی واژۆکردن زیاد بکە

بڕوانە [`docs/SIGNING.md`](docs/SIGNING.md). بە کورتی — لە ڕیپۆکەدا
بڕۆ بۆ **Settings → Secrets and variables → Actions → New repository secret**:

| Secret | بەها |
| --- | --- |
| `CERT_P12_BASE64` | `base64 -i YourDistribution.p12` |
| `CERT_PASSWORD` | ئەو وشەی نهێنییەی کە لە کاتی export ـی .p12 دانا |
| `PROVISIONING_PROFILE_BASE64` | `base64 -i YourProfile.mobileprovision` |
| `TEAM_ID` | Team ID ـی Apple Developer ـەکەت |
| `BUNDLE_ID` | bundle ID ـی ئەپەکە، بۆ نموونە `com.boone.app` |
| `PROFILE_NAME` | (ئیختیاری) ناوی provisioning profile ـەکە |

- Secrets تەنها لەناو job ـەکەدا دەخوێنرێنەوە، لە `$RUNNER_TEMP`
  decode دەکرێن، و لە کۆتایی job ـەکەدا دەسڕدرێنەوە.
- ئەگەر هەر secret ـێک نەبێت، کاری واژۆکراو **بە پەیامێکی ڕوون
  دەپەڕێنرێت** — هەرگیز لە نیوەدا بە هەڵەیەکی ناڕوون ناوەستێت.
- هەرگیز certificate، وشەی نهێنی یان token لە چات، issue، یان
  فایلدا مەنێرە. ئەگەر دزەی کرد، لە Apple Developer بیسڕەوە و
  بیگۆڕە.

## سنوورەکان — پێش ئەوەی پلان دابنێیت بیانخوێنەوە

1. **ئەپی داخراوی App Store لە IPA ـوە بە تەواوی دروست ناکرێتەوە.**
   IPA کۆدی کۆمپایلکراو و encrypted ـی تێدایە، سۆرسی تێدا نییە.
   ئەم سیستەمە لە **سۆرسەوە** کار دەکات — ئەپی open-source، ئەپی
   خۆت، یان ئەپێکی نوێ کە بەپێی ڕەفتاری ئەپێکی تر نووسراوە.
2. **IPA ـی بێ واژۆ بە خۆی نادامەزرێت.** دەبێت بە certificate و
   provisioning profile بیواژۆ بکەیت (هی خۆت، لەسەر ئایفۆنەکەت).
3. **بەبێ Mac ناتوانیت لە Simulator ـدا کلیک بکەیت.** pipeline ـەکە
   build دەکات و unit tests لە simulator بەڕێوە دەبات، بەڵام
   دەستڕاگەیشتن بە Simulator ـی GUI نییە.
4. **یاساکانی Apple دەگۆڕێن.** Xcode 26 / iOS 26 SDK لە 28ـی
   نیسانی 2026 ـەوە بۆ App Store Connect پێویستە؛ Apple ڕایگەیاندووە
   لە نیسانی 2027 ـەوە iOS 27 SDK پێویست دەبێت. ئەم ڕیپۆیە Xcode 26
   بە major version دیاری دەکات و وەشانە وردەکە لە هەر log ـێکدا
   دەنووسێت، بۆیە گۆڕان بۆ 27 گۆڕانێکی یەک دێڕە.
5. **Build لە ڕیپۆی تایبەتدا بەخۆڕایی نییە.** ڕیپۆی گشتی خولەکی
   Mac ـی بەخۆڕایی هەیە؛ ڕیپۆی تایبەت خولەکەکان بە 10× ی ڕێژەی
   Linux بەکاردەهێنێت.

## دۆخی پشکنین

لە Linux پشکنراوە — YAML، plist، `project.pbxproj`، سکریپتەکان
(`bash -n`)، و گەڕان بۆ secrets. **build ـی Mac لێرە پشکنراوە
نییە** — `xcodebuild` لە Linux نییە. یەکەم run ـی GitHub Actions
یەکەم build ـی ڕاستی Mac ـە، و log ـەکەی بەڵگەیە.
