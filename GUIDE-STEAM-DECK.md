# How to install and run a game on steam deck (machine)

In Desktop mode, go to [release page](https://github.com/pjohno/lepton-x86_64/releases) and download the latest `*.install.sh`, `*.tar.gz` and `*.tar.gz.sha256`.

![install page showing](extra/screenshots/Screenshot_20261110_094313.png)

Assuming all three files in Downloads folder, open in Dolphin.

![](extra/screenshots/Screenshot_20261110_094534.png)

Double click on the install file. Accept to Launch and continue -- **no password is required at any stage**:

![Accept Launch](extra/screenshots/Screenshot_20261110_094552.png)

Alternatively you could run from the terminal.

Select to install the new tool
![Accept Launch](extra/screenshots/Screenshot_20261110_094634.png)

and you should see some shortcuts appear on the desktop.

![Accept Launch](extra/screenshots/Screenshot_20261110_094713.png)

Now download an apk, it **must** be `universal` or `x86_64`, and most playstore apps won't work. Apps on [https://f-droid.org/](https://f-droid.org/) should all work. Online games with anti-cheat can ban your account: see [GAMES.md](GAMES.md). Download latest `*.apkm` and put it in a folder somewhere.

Then click on `Leptron: Install Game` and select your apk. The first time, it asks where to keep your Android Library, the folder your games are installed into: the default `~/Android_Library` is fine. After that the game no longer needs the downloaded file.

![Add apk](extra/screenshots/Screenshot_20261110_094844.png)

You need to close steam to add the shortcut

![Close steam](extra/screenshots/Screenshot_20261110_094913.png)

The shortcut uses the versioned Lepton tool you selected during installation.
To change it later, open **Properties > Compatibility** and select a specific
Lepton version, as you would select Proton. A compatible choice is recorded in
the Android Library for desktop and CLI launches. A runtime change may require
a confirmed migration with a backup; incompatible choices preserve your data.

There is no default app runtime. If you previously selected **Leptron (each game's
own Android runtime)**, keep the shortcut and select a versioned Lepton tool.
The updated installer retires the separate dispatcher registration. Keeping the
shortcut preserves its artwork and controller settings. See the
[cleanup guide](INSTALL-STEAM-DECK.md#retiring-development-dispatcher-tools).

![Close steam](extra/screenshots/Screenshot_20261110_095026.png)

Click play in desktop mode to test

![Close steam](extra/screenshots/Screenshot_20261110_095101.png)

**NOTE** Touchscreen isn't working in desktop mode, so exit to gamemode.

Before starting the game, go to controller settings, `Edit Layout > Action Sets > Default > Add Always On Command > System > Touchscreen Native Support`. 

![Always on Command](extra/screenshots/20261110095340_1.jpg)

You should be able to touch the screen and it register now. The steam deck controller should be working as a gamepad in games.

![In game screeshot](extra/screenshots/20261110095457_1.jpg)

## Google Play (GApps Runtimes only)

Release Runtimes have no Google services. With a GApps Runtime you built
yourself ([GAPPS.md](GAPPS.md)), add the Play Store APK to your Library in
Leptron and run it with that Runtime, then install and play games from the
Play Store. See [GAPPS.md](GAPPS.md#the-play-store-as-a-library-app). The
**Google Play (Lepton)** shortcut earlier versions added no longer starts; it
explains what to do and deletes nothing.

## Choosing the runtime for a game

General utilities use the latest base management tool. New games select the
latest base automatically if only base runtimes are installed; mixed variants
show a chooser with the latest base suggested. Existing games keep their own
assignments. See [management and safe recovery](MAINTENANCE.md).
