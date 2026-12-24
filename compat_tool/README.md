# lepton compatibility tool

This compatibility tool is invoked by steam to launch an `.apk` game.

For v0.5.0, select a versioned Lepton tool in Steam's **Properties > Compatibility**.
Its shared launcher validates the Android Library profile and records compatible
selections for desktop and CLI launches. See the [Library guide](android-library.md)
and [retired development tools investigation](steam-tool-investigation.md).

## Building rootfs image

We don't store the rootfs image in this repository as it is quite large, build it first via `./do_build.sh` in the `image` sibling directory.

# General usage information

[usage](usage.md)

# Debugging/Development

[debugging](debugging.md),
[vscode](vscode.md)

# Configuration

[configuration](configuration.md)

# Profiling, tracing, graphics debugging

[perfetto](perfetto.md),
[gfxreconstruct](gfxreconstruct.md),
[renderdoc](renderdoc.md)

