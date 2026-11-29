Place your icon.ico file here before running PyInstaller.

Requirements:
  - Filename: icon.ico
  - Recommended sizes: 16x16, 32x32, 48x48, 256x256 (multi-size ICO)
  - You can convert a PNG to ICO with: magick convert icon.png -define icon:auto-resize icon.ico
    or use an online converter.

The app generates its tray icon programmatically from Pillow at runtime,
so you only need icon.ico for the .exe taskbar/window icon.
