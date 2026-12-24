# Recovering an App Profile

Lepton Runtime 0.5.0 can reconstruct missing or damaged `baked/profile.json` metadata. This can help with an older App Profile or a current one whose metadata was deleted or corrupted. Legacy recovery is best effort. Successful reconstruction identifies a Runtime pin. Application compatibility is still subject to the Runtime's checks and the game's behaviour.

## Find the profile and back it up

1. Quit the game and stop its Lepton session. Check with `lepton-runtime sessions` and use `lepton-runtime stop SESSION` if necessary.
2. Find the directory that contains `baked/`. For a current Library App, use `LIBRARY/compatdata/PACKAGE`. An older Library App added to Steam may still have its data in `steamapps/compatdata/APPID` on the drive that holds the shortcut's data. An External App launched outside Steam normally uses `~/.local/share/lepton-compat-data/PACKAGE`. An External App launched through Steam uses the shortcut's compatdata directory.
3. Make a separate copy while the app is stopped. Choose a destination that does not exist.

   ```sh
   podman unshare cp -a --reflink=auto -- "$PROFILE" "$BACKUP"
   ```

Use a filesystem that supports Linux permissions and extended attributes. This copy preserves Android ownership, links, extended attributes and overlay whiteouts. Keep any existing Library backups as well. A shared Library Android Base lives outside the individual App Profile, so retain the Library's Base store.

## Identify the source Runtime

For legacy data, use the original Runtime that created it. A Library receipt in `baked/lepton-managed.json` can name the Runtime through `original_tool_id` and `original_tool_version`. An older External App may have no receipt. For an already migrated profile, provide the Runtime used **after** the last migration and keep the Library backups available. These can identify the original Android Base used with that newer image.

Use the installed Runtime folder or a trusted copy of the original bundle. Verify a release archive against its published checksum. Extract the archive into an empty folder with the original installation modes. For the older canonical release archives, use a umask of 022 and `tar --no-same-owner`. Point `--source-runtime` to the folder containing `compat_tool/`. Development versions may require a copy you kept. If several Runtimes are plausible, pass each with a separate `--source-runtime` option.

## Inspect and reconstruct

Run these commands using a Lepton Runtime that supports profile recovery.

```sh
lepton-runtime profile inspect --profile "$PROFILE" --source-runtime "$SOURCE_RUNTIME"
lepton-runtime profile reconstruct --profile "$PROFILE" --source-runtime "$SOURCE_RUNTIME"
```

Inspection reads the stored fingerprint, receipt, preserved Android Bases and applicable Library backups. Reconstruction without `--yes` previews the proposed metadata. Add `--library "$LIBRARY"` to identify a Library when needed, and `--package "$PACKAGE"` if Lepton cannot determine an External App's Android package. Both operations accept `--json`.

Recovery uses one of three evidence levels.

- **Verified.** Independent evidence identifies the Android Base and there is one matching Android image.
- **Attested.** The original Runtime receipt and the stored fingerprint agree.
- **Asserted.** You identified the source Runtime and its fingerprint matches. Independent evidence of the original Runtime is unavailable. The fingerprint covers four files and can coincide across different images or Android Bases.

After reviewing the preview, repeat reconstruction with `--yes`. For Asserted recovery, also pass `--accept-asserted --backup "$BACKUP"`. Lepton verifies the backup against the profile. Conflicting receipts, backups and unresolved Runtime identity matches prevent reconstruction. Leave the fingerprint file as it is.

Lepton keeps damaged metadata beside the replacement as `profile.json.damaged-*`. It restores history and creation information when a matching Library backup establishes them. The recovery record identifies information that was unavailable. Existing valid metadata and profiles in an interrupted operation are refused. Use the appropriate migration recovery or restore operation first if Lepton reports an interruption. Some older migration backups cannot establish whether the validation boot finished. Use the Library's restore operation in that case.

## Use the recovered profile

- **External App.** Keep using the recovered App Profile. Choose a Runtime with the pinned Android image. The exact Android Base may be preserved in the profile or acquired through the usual Base recovery procedure. Leave that profile in its original compatdata location when returning to its Steam shortcut.
- **Library App already in the Library profile.** Use the Library's existing App Profile with a Runtime whose image matches. Keep the original preserved Android Base available to the Library.
- **Library App with data elsewhere.** Make sure the app is installed in the target Library, then preview the copy with `lepton-runtime profile copy --from "$PROFILE" --library "$LIBRARY" --package "$PACKAGE"`. Repeat with `--yes` to copy it. Where offered, Gaming Mode's **Copy data** action performs the same import. The source Android data stays in place.
- **Library App switching Android images.** Run `lepton-runtime --json migrate plan --library "$LIBRARY" --package "$PACKAGE" --runtime "$DESTINATION"`. Review the result. To apply an eligible plan, use `migrate apply` with the same options and `--expect DIGEST --yes`, using the digest returned by the plan. Follow any additional confirmation requested for an unverified migration. Migration keeps a profile backup and runs an Android validation boot. Differences such as GApps versus Vanilla can make migration ineligible.

## Undo reconstruction

While the reconstructed profile is unused and unchanged, preview undo with `lepton-runtime profile reconstruct --profile "$PROFILE" --undo`, then repeat with `--yes`. Undo restores the original damaged metadata or removes the reconstructed metadata if the original was missing. It preserves the archived copy, Android data and Android Bases. Launching, importing or otherwise changing the profile can close the undo window. Use the separately verified backup and the appropriate restore procedure if undo is unavailable.
