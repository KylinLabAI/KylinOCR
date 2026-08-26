// sancask_image.h — shared image utilities for PaddleOCR inference.
//
// Header-only library providing bilinear resize, nearest-neighbor upsample,
// tensor conversion, 180° rotation, and 4-point perspective crop.
// Used by cls (direction classification), det (text detection), and
// rec (text recognition). No external dependencies (no OpenCV).
#pragma once

#include <cstdint>
#include <cmath>
#include <vector>
#include <algorithm>

namespace sancask {

/// RGB image in HWC (height × width × channel) layout, uint8 pixels.
struct Image {
    int width = 0;
    int height = 0;
    int channels = 3;  // always RGB
    std::vector<uint8_t> data;
};

/// Resize an image using bilinear interpolation.
inline Image resize_bilinear(const Image& src, int dst_w, int dst_h) {
    Image dst;
    dst.width = dst_w;
    dst.height = dst_h;
    dst.channels = src.channels;
    dst.data.resize(static_cast<size_t>(dst_w) * dst_h * src.channels);

    if (src.width <= 0 || src.height <= 0 || dst_w <= 0 || dst_h <= 0) {
        return dst;
    }

    const float x_ratio = static_cast<float>(src.width - 1) / std::max(dst_w - 1, 1);
    const float y_ratio = static_cast<float>(src.height - 1) / std::max(dst_h - 1, 1);

    for (int dy = 0; dy < dst_h; ++dy) {
        const float sy = dy * y_ratio;
        const int sy0 = std::min(static_cast<int>(sy), src.height - 1);
        const int sy1 = std::min(sy0 + 1, src.height - 1);
        const float fy = sy - sy0;

        for (int dx = 0; dx < dst_w; ++dx) {
            const float sx = dx * x_ratio;
            const int sx0 = std::min(static_cast<int>(sx), src.width - 1);
            const int sx1 = std::min(sx0 + 1, src.width - 1);
            const float fx = sx - sx0;

            for (int c = 0; c < src.channels; ++c) {
                const float v00 = src.data[(sy0 * src.width + sx0) * src.channels + c];
                const float v01 = src.data[(sy0 * src.width + sx1) * src.channels + c];
                const float v10 = src.data[(sy1 * src.width + sx0) * src.channels + c];
                const float v11 = src.data[(sy1 * src.width + sx1) * src.channels + c];
                const float v = v00 * (1.f - fx) * (1.f - fy)
                              + v01 * fx * (1.f - fy)
                              + v10 * (1.f - fx) * fy
                              + v11 * fx * fy;
                dst.data[(dy * dst_w + dx) * src.channels + c] =
                    static_cast<uint8_t>(std::round(std::clamp(v, 0.f, 255.f)));
            }
        }
    }
    return dst;
}

/// Upsample an image by an integer factor using nearest-neighbor interpolation.
/// Used to upsample the det segmentation map back to the original image size.
/// @param src Source image (typically the det output map).
/// @param scale_x Horizontal scale factor (src_w * scale_x = dst_w).
/// @param scale_y Vertical scale factor (src_h * scale_y = dst_h).
/// @param dst_w Destination width.
/// @param dst_h Destination height.
inline Image upsample_nearest(const Image& src, int dst_w, int dst_h) {
    Image dst;
    dst.width = dst_w;
    dst.height = dst_h;
    dst.channels = src.channels;
    dst.data.resize(static_cast<size_t>(dst_w) * dst_h * src.channels);

    if (src.width <= 0 || src.height <= 0 || dst_w <= 0 || dst_h <= 0) {
        return dst;
    }

    for (int dy = 0; dy < dst_h; ++dy) {
        const int sy = std::min(dy * src.height / dst_h, src.height - 1);
        for (int dx = 0; dx < dst_w; ++dx) {
            const int sx = std::min(dx * src.width / dst_w, src.width - 1);
            for (int c = 0; c < src.channels; ++c) {
                dst.data[(dy * dst_w + dx) * src.channels + c] =
                    src.data[(sy * src.width + sx) * src.channels + c];
            }
        }
    }
    return dst;
}

/// Rotate an image 180 degrees.
/// Used after cls detects 180° rotation.
inline Image rotate_180(const Image& src) {
    Image dst;
    dst.width = src.width;
    dst.height = src.height;
    dst.channels = src.channels;
    dst.data.resize(src.data.size());

    for (int y = 0; y < src.height; ++y) {
        for (int x = 0; x < src.width; ++x) {
            const int src_idx = (y * src.width + x) * src.channels;
            const int dst_idx = ((src.height - 1 - y) * src.width + (src.width - 1 - x)) * src.channels;
            for (int c = 0; c < src.channels; ++c) {
                dst.data[dst_idx + c] = src.data[src_idx + c];
            }
        }
    }
    return dst;
}

/// Convert HWC uint8 image to CHW float tensor with normalization.
inline std::vector<float> to_chw_normalized(
    const Image& img, const float mean[3], const float std[3]) {
    std::vector<float> tensor(static_cast<size_t>(3) * img.width * img.height);
    const int area = img.width * img.height;
    for (int y = 0; y < img.height; ++y) {
        for (int x = 0; x < img.width; ++x) {
            const int src_idx = (y * img.width + x) * 3;
            for (int c = 0; c < 3; ++c) {
                tensor[c * area + y * img.width + x] =
                    (img.data[src_idx + c] / 255.0f - mean[c]) / std[c];
            }
        }
    }
    return tensor;
}

/// Convert a flat float array (treated as a single-channel image) to an Image
/// with channels=1. Used to convert the det segmentation map to an Image for
/// upsampling.
/// @param data Flat float array in HWC layout (1 channel).
/// @param width Image width.
/// @param height Image height.
/// @return Image with channels=1.
inline Image float_to_image_1ch(const float* data, int width, int height) {
    Image img;
    img.width = width;
    img.height = height;
    img.channels = 1;
    img.data.resize(static_cast<size_t>(width) * height);
    for (int i = 0; i < width * height; ++i) {
        // Clamp to [0, 255] — the segmentation map is in [0, 1], but we store
        // it as uint8 for compatibility with upsample_nearest. The threshold
        // comparison is done in float space before this conversion.
        img.data[i] = static_cast<uint8_t>(std::clamp(data[i] * 255.0f, 0.f, 255.f));
    }
    return img;
}

/// Crop a text region from an image given 4 corner points.
/// Uses bilinear interpolation of the 4 corners to map destination pixels
/// back to source coordinates (perspective-like warp).
///
/// @param src Source image (HWC, RGB).
/// @param pts 8 floats: [x0,y0, x1,y1, x2,y2, x3,y3]
///            ordered clockwise: top-left, top-right, bottom-right, bottom-left.
/// @return Cropped image containing the text region, aligned to horizontal.
inline Image crop_text_region(const Image& src, const float pts[8]) {
    // Compute width (longer horizontal side) and height (longer vertical side)
    const float w1 = std::sqrt((pts[2] - pts[0]) * (pts[2] - pts[0]) +
                               (pts[3] - pts[1]) * (pts[3] - pts[1]));
    const float w2 = std::sqrt((pts[6] - pts[4]) * (pts[6] - pts[4]) +
                               (pts[7] - pts[5]) * (pts[7] - pts[5]));
    const float h1 = std::sqrt((pts[4] - pts[2]) * (pts[4] - pts[2]) +
                               (pts[5] - pts[3]) * (pts[5] - pts[3]));
    const float h2 = std::sqrt((pts[0] - pts[6]) * (pts[0] - pts[6]) +
                               (pts[1] - pts[7]) * (pts[1] - pts[7]));

    int width = static_cast<int>(std::max(w1, w2));
    int height = static_cast<int>(std::max(h1, h2));
    width = std::max(width, 1);
    height = std::max(height, 1);

    Image dst;
    dst.width = width;
    dst.height = height;
    dst.channels = src.channels;
    dst.data.resize(static_cast<size_t>(width) * height * src.channels);

    for (int y = 0; y < height; ++y) {
        const float fy = static_cast<float>(y) / std::max(height - 1, 1);
        for (int x = 0; x < width; ++x) {
            const float fx = static_cast<float>(x) / std::max(width - 1, 1);

            // Bilinear interpolation of 4 corners
            const float src_x = (1 - fx) * (1 - fy) * pts[0]
                              + fx * (1 - fy) * pts[2]
                              + fx * fy * pts[4]
                              + (1 - fx) * fy * pts[6];
            const float src_y = (1 - fx) * (1 - fy) * pts[1]
                              + fx * (1 - fy) * pts[3]
                              + fx * fy * pts[5]
                              + (1 - fx) * fy * pts[7];

            // Sample source at (src_x, src_y) with bilinear interpolation
            int sx0 = static_cast<int>(src_x);
            int sy0 = static_cast<int>(src_y);
            int sx1 = sx0 + 1;
            int sy1 = sy0 + 1;
            sx0 = std::max(0, std::min(sx0, src.width - 1));
            sy0 = std::max(0, std::min(sy0, src.height - 1));
            sx1 = std::max(0, std::min(sx1, src.width - 1));
            sy1 = std::max(0, std::min(sy1, src.height - 1));
            const float dx = src_x - sx0;
            const float dy = src_y - sy0;

            for (int c = 0; c < src.channels; ++c) {
                const float v00 = src.data[(sy0 * src.width + sx0) * src.channels + c];
                const float v01 = src.data[(sy0 * src.width + sx1) * src.channels + c];
                const float v10 = src.data[(sy1 * src.width + sx0) * src.channels + c];
                const float v11 = src.data[(sy1 * src.width + sx1) * src.channels + c];
                const float v = v00 * (1 - dx) * (1 - dy)
                              + v01 * dx * (1 - dy)
                              + v10 * (1 - dx) * dy
                              + v11 * dx * dy;
                dst.data[(y * width + x) * src.channels + c] =
                    static_cast<uint8_t>(std::round(std::clamp(v, 0.f, 255.f)));
            }
        }
    }
    return dst;
}

}  // namespace sancask
