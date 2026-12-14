# Maintainer guide: signing key, secrets, releases

The release workflow needs one secret and one variable:

| name | kind | value |
|---|---|---|
| `COMPONENTS_SIGNING_KEY` | repository **secret** | the private Ed25519 seed: base64 of the raw 32 bytes, exactly as `keygen.py` writes it (one line) |
| `COMPONENTS_KEY_ID` | repository **variable** (a secret also works) | the key id, e.g. `harmonia-components-1` (default when unset) |

and the matching public key committed as `keys/<key id>.pub`. A release
without these fails in its first job, before any build starts.

## 1. Create the signing key (once, on your own machine)

```sh
git clone https://github.com/gadgetmies/harmonia-components
cd harmonia-components
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python keygen.py --private-out ~/harmonia-components-1.key --key-id harmonia-components-1
```

It prints:

```
key id: harmonia-components-1
public key: <44 base64 characters>
private seed written to /Users/<you>/harmonia-components-1.key (...)
```

`keygen.py` writes the private seed with mode 0600, refuses to overwrite a
file, and refuses any path inside this repository. **The private seed must
never be committed, pasted into an issue, or stored in the repository.**

Store the private seed safely: copy the file's one line into a password
manager entry (for example "Harmonia components signing key
harmonia-components-1"), set the secret in step 2, then delete the file:

```sh
rm ~/harmonia-components-1.key
```

## 2. Set the repository secret and variable

**Web UI:** github.com/gadgetmies/harmonia-components → **Settings** →
**Secrets and variables** → **Actions**:

- **Secrets** tab → **New repository secret** → Name `COMPONENTS_SIGNING_KEY`,
  Secret: the one line from the key file (the base64 seed) → **Add secret**.
- **Variables** tab → **New repository variable** → Name `COMPONENTS_KEY_ID`,
  Value `harmonia-components-1` → **Add variable**.

**Or with the GitHub CLI** (before deleting the key file):

```sh
gh secret set COMPONENTS_SIGNING_KEY --repo gadgetmies/harmonia-components < ~/harmonia-components-1.key
gh variable set COMPONENTS_KEY_ID --repo gadgetmies/harmonia-components --body harmonia-components-1
```

Optional: the publish job runs in the GitHub environment
`components-release` (created on first use). Under **Settings** →
**Environments** → `components-release` you can add required reviewers, so
every release waits for your approval before it is signed and published.

## 3. Publish the public key

```sh
printf '%s\n' '<public key printed by keygen.py>' > keys/harmonia-components-1.pub
```

Also fill in the "Public signing key" table in `README.md`, then commit and
push:

```sh
git add keys/harmonia-components-1.pub README.md
git commit -m "Publish the harmonia-components-1 public key"
git push origin main
```

## 4. The desktop app picks the key up by itself

The Harmonia desktop installer build checks out this repository and builds
every `keys/<key id>.pub` into the app it packages (`trusted-keys.json` next
to the install marker). Nothing needs editing in the desktop source: rebuild
the installers after step 3 and they trust the new key. An app built before
the key was published refuses every manifest signed with it.

## 5. Cut a release

Optional dry run first (builds every platform, no signing, no release): on
GitHub → **Actions** → **release** → **Run workflow**, enter the release id
(e.g. `2026.10.25.1`) and untick **publish**. The unsigned release directory
is kept as the workflow artifact `component-release-<release>-unsigned`.

Then push the tag (release id = tag = `YYYY.MM.DD.N`, never reused):

```sh
git checkout main && git pull
git tag 2026.10.25.1
git push origin 2026.10.25.1
```

(Or **Run workflow** with **publish** ticked: the workflow creates the tag
itself on the commit it ran on.)

When the run is green, the release is at
`https://github.com/gadgetmies/harmonia-components/releases/tag/2026.10.25.1`
and is the one `releases/latest/download/manifest.json` serves. Check it as
described in `README.md` → "Verifying a download".

A version bump of a component means: update `versions.toml` (download the new
tarball and record its sha256), push, and cut a new release.

## Key rotation

Generate `harmonia-components-2` (steps 1 and 3 with the new id), ship a desktop app built after both keys are in `keys/`, then switch `COMPONENTS_SIGNING_KEY` + `COMPONENTS_KEY_ID` to the new key and keep `keys/harmonia-components-1.pub` for verifying old releases.
If a private key leaks, delete its `keys/<id>.pub` and rebuild the desktop installers at once, rotate as above, and mark the affected releases in `keys/README.md`.

## Cutting an FFmpeg development package release

No secret is needed: the package is attested (OIDC) and checksummed, not signed with the
manifest key. It is a separate release series and never becomes "latest".

1. Change the FFmpeg version (`[sources.ffmpeg8]` and `[packages.ffmpeg-dev]` in `versions.toml`,
   hash recorded from the downloaded tarball and its PGP signature checked) or the feature set
   (`ffmpeg_features.py`); Harmonia's `packaging/desktop/pyav/build_pyav.py` must generate the
   same flags (its `prebuilt.check` refuses a package that differs).
2. Dry run: dispatch the `ffmpeg-dev` workflow with `publish=false` (or push a branch the
   workflow is configured for); both platform archives appear as workflow artifacts.
3. Publish: push the tag `ffmpeg-dev-<ffmpeg version>-<n>` (for example
   `git tag ffmpeg-dev-8.1.3-1 && git push origin ffmpeg-dev-8.1.3-1`), or dispatch with that tag.
   The tag must start with the version in `versions.toml`; a published tag is never reused: a
   rebuild is `-2`.
4. Copy each archive's URL and sha256 from the release's `SHA256SUMS` into
   `packaging/desktop/pyav/versions.toml` `[prebuilt]` in the Harmonia repository.

## Cutting a PyAV wheel release

No secret is needed: like the FFmpeg development package, the wheels are attested (OIDC) and
checksummed, not signed with the manifest key; a separate release series, never "latest".
Harmonia's release builds download these wheels by pin and never build or reuse a local `av` wheel.

1. Change what the wheel is built from, in `versions.toml` `[pyav_wheel]`: the PyAV sdist (version,
   URL, sha256 recorded from the download), or the FFmpeg development package (publish a new
   `ffmpeg-dev-*` release first; then `ffmpeg_dev_release`, `ffmpeg_version` and the two asset
   URLs and sha256 from its `SHA256SUMS`). `ffmpeg_version` must equal `[packages.ffmpeg-dev]`;
   the tests check it. A change to the build scripts alone also needs a new `<n>`.
2. Dry run: dispatch the `pyav-wheel` workflow with a tag and `publish=false`; both wheels appear
   as workflow artifacts (and `verify.json` / `build.log` as log artifacts).
3. Publish: push the tag `pyav-wheel-<pyav version>-ffmpeg-<ffmpeg version>-<n>` (for example
   `git tag pyav-wheel-17.1.0-ffmpeg-8.1.3-1 && git push origin pyav-wheel-17.1.0-ffmpeg-8.1.3-1`),
   or dispatch with that tag. The tag must carry the versions in `versions.toml`; a published tag
   is never reused: a rebuild is `-2`.
4. Copy the URL and sha256 of each wheel from the release's `SHA256SUMS` / asset list into
   `packaging/desktop/pyav/versions.toml` `[wheel]` in the Harmonia repository (its
   `docs/packaging-notes.md` -> "PyAV: only the LGPL build" lists the steps). If GitHub rewrote the
   `+` of an asset name, the workflow's last step prints the real URL: pin that.
