// A private local helper for the desktop build. No file-format parsers or URLs.
// Stdin is exactly width * height bytes of 8-bit gray, stdout is UTF-8 text.
#include <tesseract/baseapi.h>
#include <leptonica/allheaders.h>

#include <charconv>
#include <cstdio>
#include <cstring>
#include <memory>
#include <string_view>
#include <vector>

#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

static int number(std::string_view raw) {
    int result = 0;
    const auto end = raw.data() + raw.size();
    auto parsed = std::from_chars(raw.data(), end, result);
    if (parsed.ec != std::errc{} || parsed.ptr != end) {
        return -1;
    }
    return result;
}

int main(int argc, char** argv) {
#ifdef _WIN32
    _setmode(_fileno(stdin), _O_BINARY);
    _setmode(_fileno(stdout), _O_BINARY);
#endif
    if (argc != 5) return 1;
    const int width = number(argv[1]);
    const int height = number(argv[2]);
    const int mode = number(argv[3]);
    const std::string_view lang(argv[4]);
    if (width < 1 || width > 3200 || height < 1 || height > 3200 ||
        (mode != 3 && mode != 6 && mode != 11) ||
        (lang != "kor" && lang != "kor+eng")) return 2;
    std::vector<unsigned char> pixels(static_cast<size_t>(width) * height);
    if (std::fread(pixels.data(), 1, pixels.size(), stdin) != pixels.size()) return 3;
    // Only the in-memory grayscale interface is used, never diagnostic image output.
    setMsgSeverity(L_SEVERITY_ERROR);
    tesseract::TessBaseAPI api;
    if (api.Init("./tessdata", argv[4], tesseract::OEM_LSTM_ONLY)) return 4;
    api.SetPageSegMode(static_cast<tesseract::PageSegMode>(mode));
    api.SetImage(pixels.data(), width, height, 1, width);
    std::unique_ptr<char[]> result(api.GetUTF8Text());
    if (!result) return 5;
    size_t size = std::strlen(result.get());
    return std::fwrite(result.get(), 1, size, stdout) == size ? 0 : 6;
}
