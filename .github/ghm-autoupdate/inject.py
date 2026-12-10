# GitHub Manager Auto Update (kit version 7): runs inside the GitHub Actions build, before the APK is compiled.
# It adds the update checker to the app module for this build only. Your repository files are not changed.
import glob
import os
import re
import sys

repo = os.environ.get("GITHUB_REPOSITORY", "")
run = int(os.environ.get("GITHUB_RUN_NUMBER", "1") or 1)
version = (os.environ.get("GHM_VERSION", "") or "").strip()
kit = os.path.dirname(os.path.abspath(__file__))
root = os.getcwd()


def app_gradle(d):
    for n in ("build.gradle", "build.gradle.kts"):
        p = os.path.join(d, n)
        if os.path.isfile(p):
            t = open(p, encoding="utf-8", errors="ignore").read()
            if "com.android.application" in t:
                return p
    return None


found = []
for dp, dn, fn in os.walk(root):
    dn[:] = [x for x in dn if x not in (".git", "build", ".gradle", "node_modules", "APK")]
    if dp.replace("\\", "/").endswith("src/main") and "AndroidManifest.xml" in fn:
        mod = os.path.dirname(os.path.dirname(dp))
        g = app_gradle(mod)
        if g:
            found.append((mod.count(os.sep), mod, dp, g))

if not found:
    print("Auto Update: no Android app module found. Auto Update works with Android Gradle apps.")
    sys.exit(1)
found.sort()
_, mod, main, gradle = found[0]
print("Auto Update: app module =", mod)

# 1. manifest: permissions, provider, "Check for updates" screen
mf = os.path.join(main, "AndroidManifest.xml")
t = open(mf, encoding="utf-8").read()
if "com.ghm.autoupdate" not in t:
    perms = ""
    for p in ("android.permission.INTERNET", "android.permission.ACCESS_NETWORK_STATE", "android.permission.REQUEST_INSTALL_PACKAGES", "android.permission.POST_NOTIFICATIONS"):
        if p not in t:
            perms += '\n    <uses-permission android:name="' + p + '" />'
    t = re.sub(r"(<manifest[^>]*>)", lambda m: m.group(1) + perms, t, count=1)
    prefs_filter = ""
    if "APPLICATION_PREFERENCES" not in t:
        prefs_filter = '\n            <intent-filter>\n                <action android:name="android.intent.action.APPLICATION_PREFERENCES" />\n                <category android:name="android.intent.category.DEFAULT" />\n            </intent-filter>\n        '
    block = (
        '\n        <provider android:name="com.ghm.autoupdate.GhmProvider" android:authorities="${applicationId}.ghm.autoupdate" android:exported="false" android:grantUriPermissions="true" />'
        '\n        <service android:name="com.ghm.autoupdate.GhmJobService" android:permission="android.permission.BIND_JOB_SERVICE" android:exported="false" />'
        '\n        <activity android:name="com.ghm.autoupdate.GhmSettingsActivity" android:label="Check for updates" android:exported="true" android:theme="@android:style/Theme.DeviceDefault.Light">'
        + prefs_filter + '</activity>\n    '
    )
    if "</application>" not in t:
        print("Auto Update: AndroidManifest.xml has no application element")
        sys.exit(1)
    t = t.replace("</application>", block + "</application>", 1)
    open(mf, "w", encoding="utf-8").write(t)

# 2. the update checker itself (every .java file of the kit)
d = os.path.join(main, "java", "com", "ghm", "autoupdate")
os.makedirs(d, exist_ok=True)
for f in [os.path.join(kit, n) for n in ("GhmProvider.java", "GhmSettingsActivity.java", "GhmJobService.java")]:
    src = open(f, encoding="utf-8").read().replace("__GHM_REPO__", repo)
    open(os.path.join(d, os.path.basename(f)), "w", encoding="utf-8").write(src)

gt = open(gradle, encoding="utf-8").read()

# 3. version name you typed in GitHub Manager
if version:
    m = re.search(r"(?m)^(\s*versionName\s*=?\s*[\"'])([^\"'\n]*)([\"'])", gt)
    if m:
        gt = gt[: m.start(2)] + version + gt[m.end(2):]
        print("Auto Update: versionName ->", version)
    else:
        print("Auto Update: versionName is not a plain text in", gradle, "- it was not changed")

# 4. every build must be a higher build number than the one before: versionCode = your versionCode + run number
m = re.search(r"(?m)^(\s*versionCode\s*=?\s*)(\d+)", gt)
if m:
    new = int(m.group(2)) + run
    gt = gt[: m.start(2)] + str(new) + gt[m.end(2):]
    print("Auto Update: versionCode", m.group(2), "->", new)
else:
    print("Auto Update: versionCode is not a plain number in", gradle, "- raise it yourself for every release")
open(gradle, "w", encoding="utf-8").write(gt)
print("Auto Update: added for", repo)
