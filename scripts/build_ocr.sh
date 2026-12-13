#!/usr/bin/env bash
set -euo pipefail
# Run on x86_64 Linux with CMake, Ninja, GCC and (for Windows) MinGW-w64 POSIX.
root=$(cd "$(dirname "$0")/..";pwd)
target=${1:?linux or windows}
work=${2:?use a dedicated build directory}
mkdir -p "$work/sources"
work=$(cd "$work";pwd)
src="$work/sources"
arch="$work/$target"
prefix="$arch/prefix"
mkdir -p "$arch"
common=(-G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$prefix" -DBUILD_SHARED_LIBS=OFF)
compiler=g++
case "$target" in
linux) ;;
windows)
compiler=x86_64-w64-mingw32-g++-posix
common+=(-DCMAKE_SYSTEM_NAME=Windows -DLEPT_TIFF_RESULT=1 -DCMAKE_SYSTEM_PROCESSOR=x86_64 -DCMAKE_C_COMPILER=x86_64-w64-mingw32-gcc-posix -DCMAKE_CXX_COMPILER="$compiler" -DCMAKE_RC_COMPILER=x86_64-w64-mingw32-windres -DCMAKE_EXE_LINKER_FLAGS=-static)
;;
*) exit 1 ;;
esac
source_tar(){
 local name=$1 version=$2 checksum=$3
 local file="$src/$version.tar.gz"
 if [[ ! -f "$file" ]];then curl -fsSL "https://codeload.github.com/$name/tar.gz/refs/tags/$version" -o "$file";fi
 echo "$checksum  $file" |sha256sum --check
 if [[ ! -d "$src/${name#*/}-$version" ]];then tar -xzf "$file" --no-same-owner -C "$src";fi
}
source_tar DanBloomberg/leptonica 1.87.0 fa2b40c5caea96d1bb93a97486262aed8731b69ce25a84a6bf5d25323e33f631
source_tar tesseract-ocr/tesseract 5.5.4 a8dbf8b8c8ee427ff6ad1d99116502feaf59440af1adb893caf60a6576826cf4
cmake -S "$src/leptonica-1.87.0" -B "$arch/lept" "${common[@]}" -DSW_BUILD=OFF -DBUILD_PROG=OFF \
  -DENABLE_{ZLIB,PNG,GIF,JPEG,TIFF,WEBP,OPENJPEG}=OFF
cmake --build "$arch/lept" -j "${JOBS:-4}" --target install
cmake -S "$src/tesseract-5.5.4" -B "$arch/tess" "${common[@]}" -DCMAKE_PREFIX_PATH="$prefix" \
  -DCMAKE_CXX_FLAGS=-DTESSERACT_DISABLE_DEBUG_FONTS -DBUILD_TRAINING_TOOLS=OFF -DOPENMP_BUILD=OFF -DENABLE_NATIVE=OFF -DGRAPHICS_DISABLED=ON \
  -DDISABLED_LEGACY_ENGINE=ON -DDISABLE_TIFF=ON -DDISABLE_ARCHIVE=ON -DDISABLE_CURL=ON \
  -DENABLE_CCACHE=OFF -DENABLE_NINJA_POOL=OFF -DBUILD_TESTS=OFF
cmake --build "$arch/tess" --target libtesseract -j "${JOBS:-4}"
if [[ "$target" == windows ]];then
  out="$arch/reader.exe"
  tess=libtesseract55.a
  link=("$prefix/lib/libleptonica-1.87.0.dll" -static -lws2_32)
else
  out="$arch/reader"
  tess=libtesseract.a
  link=("$prefix/lib/libleptonica.a" -pthread -static-libstdc++ -static-libgcc -lm)
fi
"$compiler" -O2 -s -std=c++17 -I"$prefix/include" -I"$src/tesseract-5.5.4/include" -I"$arch/tess/include" \
  "$root/scripts/reader.cpp" "$arch/tess/$tess" "${link[@]}" -o "$out"
