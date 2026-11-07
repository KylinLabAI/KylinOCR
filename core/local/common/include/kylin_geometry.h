// kylin_geometry.h — geometry utilities for det postprocessing.
//
// Provides convex hull (Andrew's monotone chain), minAreaRect (rotating
// calipers on convex hull), and box unclip expansion. Used by the DB
// (Differentiable Binarization) text detection postprocessing to convert
// the segmentation map into 4-point text boxes.
//
// No external dependencies (no OpenCV) — pure C++ header-only library.
#pragma once

#include <cmath>

// MSVC only defines M_PI when _USE_MATH_DEFINES is set before <cmath>.
// Provide a portable fallback so this header builds on every toolchain
// (GCC/Clang already define M_PI; the #ifndef keeps them untouched).
#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif
#include <vector>
#include <algorithm>

namespace kylin {

struct Point {
    float x, y;
};

struct RotatedRect {
    Point corners[4];  // clockwise: top-left, top-right, bottom-right, bottom-left
    Point center;
    float width;   // longer side
    float height;  // shorter side
    float angle;   // rotation angle in degrees (0° = horizontal)
};

/// Compute the 2D cross product of vectors OA × OB.
/// Used by convex_hull to determine turn direction.
inline float cross(const Point& O, const Point& A, const Point& B) {
    return (A.x - O.x) * (B.y - O.y) - (A.y - O.y) * (B.x - O.x);
}

/// Compute the convex hull of a set of 2D points.
/// Uses Andrew's monotone chain algorithm — O(n log n).
/// @param points Input points.
/// @return Convex hull vertices in counter-clockwise order.
inline std::vector<Point> convex_hull(std::vector<Point> points) {
    const int n = static_cast<int>(points.size());
    if (n < 3) return points;

    // Sort by x, then y
    std::sort(points.begin(), points.end(), [](const Point& a, const Point& b) {
        return (a.x < b.x) || (a.x == b.x && a.y < b.y);
    });

    std::vector<Point> hull(2 * n);
    int k = 0;

    // Build lower hull
    for (int i = 0; i < n; ++i) {
        while (k >= 2 && cross(hull[k - 2], hull[k - 1], points[i]) <= 0) k--;
        hull[k++] = points[i];
    }

    // Build upper hull
    const int lower = k + 1;
    for (int i = n - 2; i >= 0; --i) {
        while (k >= lower && cross(hull[k - 2], hull[k - 1], points[i]) <= 0) k--;
        hull[k++] = points[i];
    }

    hull.resize(k - 1);
    return hull;
}

/// Compute the minimum-area bounding rectangle of a set of points.
/// Uses the rotating calipers approach on the convex hull — O(h^2) where
/// h is the hull size (typically small for text regions).
/// @param points Input points (typically all pixels in a connected component).
/// @return The minimum-area rotated bounding rectangle.
inline RotatedRect min_area_rect(const std::vector<Point>& points) {
    RotatedRect result{};

    if (points.size() < 3) {
        // Degenerate case: return a point
        if (!points.empty()) {
            result.center = points[0];
            for (int i = 0; i < 4; ++i) result.corners[i] = points[0];
        }
        result.width = 0;
        result.height = 0;
        result.angle = 0;
        return result;
    }

    // Step 1: Compute convex hull
    auto hull = convex_hull(points);
    const int h = static_cast<int>(hull.size());
    if (h < 3) {
        // Degenerate: compute axis-aligned bbox
        float min_x = hull[0].x, max_x = hull[0].x;
        float min_y = hull[0].y, max_y = hull[0].y;
        for (const auto& p : hull) {
            min_x = std::min(min_x, p.x);
            max_x = std::max(max_x, p.x);
            min_y = std::min(min_y, p.y);
            max_y = std::max(max_y, p.y);
        }
        result.corners[0] = {min_x, min_y};
        result.corners[1] = {max_x, min_y};
        result.corners[2] = {max_x, max_y};
        result.corners[3] = {min_x, max_y};
        result.center = {(min_x + max_x) / 2, (min_y + max_y) / 2};
        result.width = max_x - min_x;
        result.height = max_y - min_y;
        result.angle = 0;
        return result;
    }

    // Step 2: Try each hull edge as a potential rectangle orientation
    float min_area = std::numeric_limits<float>::max();
    RotatedRect best{};

    for (int i = 0; i < h; ++i) {
        const int j = (i + 1) % h;
        const float dx = hull[j].x - hull[i].x;
        const float dy = hull[j].y - hull[i].y;
        const float edge_len = std::sqrt(dx * dx + dy * dy);
        if (edge_len < 1e-6f) continue;

        // Unit vector along the edge
        const float ux = dx / edge_len;
        const float uy = dy / edge_len;
        // Perpendicular unit vector
        const float vx = -uy;
        const float vy = ux;

        // Project all hull points onto (u, v) axes
        float min_u = hull[0].x * ux + hull[0].y * uy;
        float max_u = min_u;
        float min_v = hull[0].x * vx + hull[0].y * vy;
        float max_v = min_v;

        for (int k = 1; k < h; ++k) {
            const float pu = hull[k].x * ux + hull[k].y * uy;
            const float pv = hull[k].x * vx + hull[k].y * vy;
            min_u = std::min(min_u, pu);
            max_u = std::max(max_u, pu);
            min_v = std::min(min_v, pv);
            max_v = std::max(max_v, pv);
        }

        const float w = max_u - min_u;
        const float hgt = max_v - min_v;
        const float area = w * hgt;

        if (area < min_area) {
            min_area = area;

            // Convert back to original coordinates
            // The rectangle is defined by (min_u, min_v) to (max_u, max_v) in (u,v) space
            // Convert corners back to (x, y) space
            const float cx_u = (min_u + max_u) / 2;
            const float cx_v = (min_v + max_v) / 2;
            best.center.x = cx_u * ux + cx_v * vx;
            best.center.y = cx_u * uy + cx_v * vy;

            // 4 corners in (u, v) space, converted back to (x, y)
            const float cu[4] = {min_u, max_u, max_u, min_u};
            const float cv[4] = {min_v, min_v, max_v, max_v};
            for (int c = 0; c < 4; ++c) {
                best.corners[c].x = cu[c] * ux + cv[c] * vx;
                best.corners[c].y = cu[c] * uy + cv[c] * vy;
            }

            best.width = std::max(w, hgt);   // longer side
            best.height = std::min(w, hgt);  // shorter side
            best.angle = std::atan2(dy, dx) * 180.0f / static_cast<float>(M_PI);
        }
    }

    return best;
}

/// Expand a 4-point box outward by a given ratio, DB-style.
/// Used to unclip text regions detected by DB: the segmentation map is the
/// shrunk text kernel, so every edge moves outward by the same distance
/// `area × ratio / perimeter` (PaddleOCR's unclip semantics). Scaling each
/// corner away from the centre instead would leave long lines far too thin.
/// @param corners 4 corners of a rectangle, clockwise (modified in place).
/// @param ratio Expansion ratio (1.5 = PaddleOCR's default).
inline void unclip_box(Point corners[4], float ratio) {
    // Twice the polygon area (shoelace) and the perimeter.
    const float twice_area = std::fabs(
        (corners[0].x * corners[1].y - corners[1].x * corners[0].y) +
        (corners[1].x * corners[2].y - corners[2].x * corners[1].y) +
        (corners[2].x * corners[3].y - corners[3].x * corners[2].y) +
        (corners[3].x * corners[0].y - corners[0].x * corners[3].y));
    float perimeter = 0.0f;
    for (int i = 0; i < 4; ++i) {
        const int j = (i + 1) % 4;
        const float dx = corners[j].x - corners[i].x;
        const float dy = corners[j].y - corners[i].y;
        perimeter += std::sqrt(dx * dx + dy * dy);
    }
    if (perimeter <= 1e-6f) return;

    const float distance = (twice_area / 2.0f) * ratio / perimeter;

    Point center{0, 0};
    for (int i = 0; i < 4; ++i) {
        center.x += corners[i].x;
        center.y += corners[i].y;
    }
    center.x /= 4;
    center.y /= 4;

    // Rectangle axes taken from the first edge (u) and its normal (v).
    const float ux_len = std::sqrt(
        (corners[1].x - corners[0].x) * (corners[1].x - corners[0].x) +
        (corners[1].y - corners[0].y) * (corners[1].y - corners[0].y));
    if (ux_len <= 1e-6f) return;
    const float ux = (corners[1].x - corners[0].x) / ux_len;
    const float uy = (corners[1].y - corners[0].y) / ux_len;
    const float vx = -uy;
    const float vy = ux;

    float half_u = 0.0f;
    float half_v = 0.0f;
    for (int i = 0; i < 4; ++i) {
        const float du = (corners[i].x - center.x) * ux +
                         (corners[i].y - center.y) * uy;
        const float dv = (corners[i].x - center.x) * vx +
                         (corners[i].y - center.y) * vy;
        half_u = std::max(half_u, std::fabs(du));
        half_v = std::max(half_v, std::fabs(dv));
    }
    half_u += distance;
    half_v += distance;

    // Rebuild clockwise from the top-left corner in (u, v) space.
    const float su[4] = {-half_u, half_u, half_u, -half_u};
    const float sv[4] = {-half_v, -half_v, half_v, half_v};
    for (int i = 0; i < 4; ++i) {
        corners[i].x = center.x + su[i] * ux + sv[i] * vx;
        corners[i].y = center.y + su[i] * uy + sv[i] * vy;
    }
}

/// Order 4 points clockwise starting from top-left.
/// Ensures consistent corner ordering for crop_text_region.
/// @param pts 4 input points (any order, modified in place).
inline void order_points_clockwise(Point pts[4]) {
    // Sort by y (top to bottom), then split into top-2 and bottom-2
    std::sort(pts, pts + 4, [](const Point& a, const Point& b) {
        return a.y < b.y;
    });

    // Top-2: sort by x (left to right) → top-left, top-right
    if (pts[0].x > pts[1].x) std::swap(pts[0], pts[1]);

    // Bottom-2: sort by x (right to left) → bottom-right, bottom-left
    if (pts[2].x < pts[3].x) std::swap(pts[2], pts[3]);

    // Now: pts[0]=top-left, pts[1]=top-right, pts[2]=bottom-right, pts[3]=bottom-left
}

}  // namespace kylin
