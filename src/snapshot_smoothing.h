#pragma once
#include "protocol.h"
#include <algorithm>
#include <unordered_map>

namespace esp {
// Match by primitive ID rather than by array position. Nearby actors can change
// order on each scan. Frames without IDs are supported without smoothing.
class SnapshotSmoothing {
public:
    void Apply(Snapshot& snapshot, double nowMs) {
        const Header& header = snapshot.header;
        if (header.status != Active || !header.width || !header.height) {
            Reset();
            return;
        }
        if (!sequenceValid || sequence != header.sequence) {
            const auto elapsed = header.timestamp - timestamp;
            const bool continuous = sequenceValid && width == header.width && height == header.height &&
                header.timestamp > timestamp && elapsed <= 75;
            previous.clear();
            if (continuous) previous.swap(current);
            current.clear();
            for (const auto& segment : snapshot.segments) {
                if (segment.flags & 0x3FFFFFFFu) current.emplace(segment.flags, segment);
            }
            sequenceValid = true;
            sequence = header.sequence;
            timestamp = header.timestamp;
            width = header.width;
            height = header.height;
            beganMs = nowMs;
            blendMs = continuous ? std::min(25.0, static_cast<double>(elapsed)) : 0.0;
        }
        if (blendMs <= 0.0 || nowMs >= beganMs + blendMs) return;
        const auto alpha = static_cast<float>(std::clamp((nowMs - beganMs) / blendMs, 0.0, 1.0));
        const float maxMovement = static_cast<float>(std::min(width, height)) * 0.12f;
        for (auto& segment : snapshot.segments) {
            const auto found = previous.find(segment.flags);
            if (found == previous.end()) continue;
            const auto& old = found->second;
            if (std::hypot(old.x1 - segment.x1, old.y1 - segment.y1) > maxMovement ||
                std::hypot(old.x2 - segment.x2, old.y2 - segment.y2) > maxMovement) continue;
            segment.x1 = old.x1 + (segment.x1 - old.x1) * alpha;
            segment.y1 = old.y1 + (segment.y1 - old.y1) * alpha;
            segment.x2 = old.x2 + (segment.x2 - old.x2) * alpha;
            segment.y2 = old.y2 + (segment.y2 - old.y2) * alpha;
        }
    }
    void Reset() {
        sequenceValid = false;
        previous.clear();
        current.clear();
    }
private:
    std::unordered_map<uint32_t, Segment> previous, current;
    bool sequenceValid = false;
    uint32_t sequence = 0, width = 0, height = 0;
    uint64_t timestamp = 0;
    double beganMs = 0.0, blendMs = 0.0;
};
}
