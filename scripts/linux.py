import argparse, glob, os, shutil, subprocess, sys, tarfile, urllib.request

import common

SDL2_VERSION = "2.32.10"

BASE_PACKAGES = ["libc6-dev", "linux-libc-dev", "gcc", "g++", "binutils"]
BUILD_PACKAGES = ["cmake", "ninja-build", "g++", "make", "pkg-config", "ca-certificates", "libx11-dev",
                  "libxext-dev", "libxrandr-dev", "libxcursor-dev", "libxi-dev", "libxfixes-dev",
                  "libxrender-dev", "libxss-dev", "libxkbcommon-dev", "libwayland-dev", "wayland-protocols",
                  "libasound2-dev", "libpulse-dev", "libudev-dev", "libdbus-1-dev", "libgl1-mesa-dev",
                  "libegl1-mesa-dev", "libgles2-mesa-dev", "libgbm-dev", "libdrm-dev"]
SKIP_HEADERS_PREFIX = ("c++", "python", "llvm", "mach-o")
CRT_FILES = ["Scrt1.o", "crti.o", "crtn.o"]
SHARED_FILES = ["libc.so.6", "libm.so.6", "libdl.so.2", "libpthread.so.0", "librt.so.1"]
STATIC_FILES = ["libc_nonshared.a"]


def multiarch():
    return subprocess.check_output(["gcc", "-print-multiarch"]).decode().strip()


def first_file(patterns):
    for pattern in patterns:
        found = sorted(glob.glob(pattern))
        if found:
            return found[0]
    return None


def copy_required(name, dirs, dst_dir):
    src = first_file([os.path.join(d, name) for d in dirs])
    if src is None:
        sys.exit("not found: " + name)
    os.makedirs(dst_dir, exist_ok=True)
    shutil.copy2(src, os.path.join(dst_dir, name))


def collect_base(out):
    triplet = multiarch()
    std_inc = os.path.join(out, "standard", "include")
    os.makedirs(std_inc, exist_ok=True)
    for name in sorted(os.listdir("/usr/include")):
        src = os.path.join("/usr/include", name)
        if name.startswith(SKIP_HEADERS_PREFIX) or name == triplet:
            continue
        if os.path.isdir(src):
            shutil.copytree(src, os.path.join(std_inc, name), symlinks=False, dirs_exist_ok=True)
        else:
            shutil.copy2(src, std_inc)
    arch_inc = os.path.join("/usr/include", triplet)
    if not os.path.isdir(arch_inc):
        sys.exit("architecture headers not found: " + arch_inc)
    shutil.copytree(arch_inc, std_inc, symlinks=False, dirs_exist_ok=True)

    std_lib = os.path.join(out, "standard", "lib")
    rt_lib = os.path.join(out, "runtime", "lib")
    lib_dirs = ["/usr/lib/" + triplet, "/lib/" + triplet, "/usr/lib", "/lib"]
    for name in CRT_FILES + SHARED_FILES + STATIC_FILES:
        copy_required(name, lib_dirs, std_lib)
    gcc_dirs = sorted(d for d in glob.glob("/usr/lib/gcc/*/*/") if os.path.isfile(os.path.join(d, "crtbeginS.o")))
    if not gcc_dirs:
        sys.exit("gcc runtime directory not found")
    for name in ["crtbeginS.o", "crtendS.o", "libgcc.a", "libgcc_eh.a"]:
        copy_required(name, gcc_dirs, rt_lib)
    collect_cxx(out, triplet, gcc_dirs, rt_lib)


def collect_cxx(out, triplet, gcc_dirs, rt_lib):
    versions = sorted(d for d in glob.glob("/usr/include/c++/*") if os.path.isdir(d))
    if not versions:
        sys.exit("C++ headers not found: install libstdc++-dev")
    cxx_inc = os.path.join(out, "runtime", "include", "c++")
    shutil.copytree(versions[-1], cxx_inc, symlinks=False)
    arch_cxx = os.path.join("/usr/include", triplet, "c++", os.path.basename(versions[-1]))
    if not os.path.isdir(arch_cxx):
        sys.exit("architecture C++ headers not found: " + arch_cxx)
    shutil.copytree(arch_cxx, cxx_inc, symlinks=False, dirs_exist_ok=True)
    shutil.rmtree(os.path.join(out, "standard", "include", "c++"), ignore_errors=True)
    copy_required("libstdc++.a", gcc_dirs, rt_lib)


def collect_graphics(out, work):
    prefix = os.path.join(work, "prefix")
    archive = os.path.join(work, "SDL2.tar.gz")
    url = "https://github.com/libsdl-org/SDL/releases/download/release-%s/SDL2-%s.tar.gz" % (SDL2_VERSION, SDL2_VERSION)
    print("download " + url, flush=True)
    urllib.request.urlretrieve(url, archive)
    with tarfile.open(archive) as tf:
        tf.extractall(work)
    build = os.path.join(work, "sdl2-build")
    common.run(["cmake", "-S", os.path.join(work, "SDL2-" + SDL2_VERSION), "-B", build, "-G", "Ninja",
                "-DCMAKE_BUILD_TYPE=Release", "-DCMAKE_INSTALL_PREFIX=" + prefix,
                "-DCMAKE_POSITION_INDEPENDENT_CODE=ON",
                "-DSDL_SHARED=OFF", "-DSDL_STATIC=ON", "-DSDL_TEST=OFF", "-DSDL_TESTS=OFF"])
    common.run(["cmake", "--build", build, "--parallel"])
    common.run(["cmake", "--install", build])
    gfx = os.path.join(out, "graphics")
    shutil.copytree(os.path.join(prefix, "include"), os.path.join(gfx, "include"))
    os.makedirs(os.path.join(gfx, "lib"), exist_ok=True)
    shutil.copy2(os.path.join(prefix, "lib", "libSDL2.a"), os.path.join(gfx, "lib"))
    if not os.path.isfile(os.path.join(gfx, "lib", "libSDL2.a")):
        sys.exit("SDL2 static library not installed")
    for path in glob.glob(os.path.join(gfx, "include", "SDL2", "SDL_test*.h")):
        os.remove(path)


def strip_debug(out):
    count = 0
    for pattern in ("standard/lib/*.a", "standard/lib/*.o", "runtime/lib/*.a", "runtime/lib/*.o", "graphics/lib/*.a"):
        for path in sorted(glob.glob(os.path.join(out, pattern))):
            common.run(["strip", "--strip-debug", path])
            count += 1
    print("stripped debug info from %d files" % count)


def build(arch, out, work):
    for d in (out, work):
        if os.path.exists(d):
            shutil.rmtree(d)
    os.makedirs(work)
    common.run(["apt-get", "install", "-y", "-qq", "--no-install-recommends"] + BASE_PACKAGES)
    collect_base(out)
    common.run(["apt-get", "install", "-y", "-qq", "--no-install-recommends"] + BUILD_PACKAGES)
    collect_graphics(out, work)
    strip_debug(out)
    with open(os.path.join(out, "SOURCE.txt"), "w") as f:
        f.write("debian bullseye glibc, arch " + arch + "\nlibstdc++ static\nSDL2 " + SDL2_VERSION + " static\n")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--arg", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--work", default="/tmp/sdk-work")
    a = p.parse_args()
    build(a.arg, a.out, a.work)


if __name__ == "__main__":
    main()
