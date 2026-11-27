# NixOS only: the system libraries the PySide6 wheels (the GUI) load. Elsewhere `uv sync --extra gui`
# is enough. Usage:  nix-shell --run "uv run --extra gui litreview gui"
{ pkgs ? import <nixpkgs> { } }:
let
  libs = with pkgs; [
    stdenv.cc.cc.lib zlib brotli libdrm krb5
    dbus libGL libglvnd fontconfig freetype glib wayland zstd libxkbcommon
    xorg.libX11 xorg.libxcb xcb-util-cursor xorg.xcbutil xorg.xcbutilwm xorg.xcbutilimage
    xorg.xcbutilkeysyms xorg.xcbutilrenderutil
  ];
in
pkgs.mkShell {
  packages = [ pkgs.uv ];
  LD_LIBRARY_PATH = pkgs.lib.makeLibraryPath libs;
  # fonts for Qt (fontconfig) and the plugin path for xcb / wayland
  FONTCONFIG_FILE = pkgs.makeFontsConf { fontDirectories = [ pkgs.dejavu_fonts pkgs.noto-fonts-cjk-sans ]; };
}
