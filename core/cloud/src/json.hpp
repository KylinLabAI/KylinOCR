// json.hpp — minimal, dependency-free JSON reader/writer for the cloud core.
//
// Only the subset required by vendor REST contracts is supported: objects,
// arrays, strings (including \u escapes), numbers, booleans and null. It is
// deliberately private to core/cloud and never crosses the C ABI.
#pragma once

#include <cctype>
#include <cstdint>
#include <map>
#include <memory>
#include <string>
#include <utility>
#include <vector>

namespace kylin_cloud_detail {

class JsonValue {
public:
    enum class Type { Null, Bool, Number, String, Array, Object };

    Type type = Type::Null;
    bool boolean = false;
    double number = 0.0;
    std::string text;
    std::vector<JsonValue> array;
    // A map value of the incomplete enclosing type is not portable C++17;
    // shared_ptr keeps the recursive object representation standard-safe.
    std::map<std::string, std::shared_ptr<JsonValue>> object;

    bool is_null() const { return type == Type::Null; }
    bool is_string() const { return type == Type::String; }
    bool is_number() const { return type == Type::Number; }
    bool is_bool() const { return type == Type::Bool; }
    bool is_array() const { return type == Type::Array; }
    bool is_object() const { return type == Type::Object; }

    const JsonValue* get(const std::string& key) const {
        if (type != Type::Object) return nullptr;
        auto it = object.find(key);
        return it == object.end() ? nullptr : it->second.get();
    }

    std::string string_or(const std::string& fallback = "") const {
        return is_string() ? text : fallback;
    }

    std::string string_or(const std::string& key, const std::string& fallback) const {
        const JsonValue* value = get(key);
        return (value && value->is_string()) ? value->text : fallback;
    }

    double number_or(double fallback = -1.0) const {
        return is_number() ? number : fallback;
    }
};

class JsonParser {
public:
    explicit JsonParser(const std::string& source) : source_(source) {}

    bool parse(JsonValue& out, std::string& error) {
        skip_ws();
        if (!parse_value(out)) {
            error = "invalid JSON at byte " + std::to_string(pos_);
            return false;
        }
        skip_ws();
        if (pos_ != source_.size()) {
            error = "trailing JSON content at byte " + std::to_string(pos_);
            return false;
        }
        return true;
    }

private:
    const std::string& source_;
    size_t pos_ = 0;

    void skip_ws() {
        while (pos_ < source_.size() &&
               std::isspace(static_cast<unsigned char>(source_[pos_]))) {
            ++pos_;
        }
    }

    bool consume(char expected) {
        skip_ws();
        if (pos_ >= source_.size() || source_[pos_] != expected) return false;
        ++pos_;
        return true;
    }

    static void append_utf8(std::string& out, uint32_t cp) {
        if (cp <= 0x7F) {
            out.push_back(static_cast<char>(cp));
        } else if (cp <= 0x7FF) {
            out.push_back(static_cast<char>(0xC0 | (cp >> 6)));
            out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
        } else if (cp <= 0xFFFF) {
            out.push_back(static_cast<char>(0xE0 | (cp >> 12)));
            out.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
            out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
        } else {
            out.push_back(static_cast<char>(0xF0 | (cp >> 18)));
            out.push_back(static_cast<char>(0x80 | ((cp >> 12) & 0x3F)));
            out.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
            out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
        }
    }

    bool hex4(uint32_t& value) {
        if (pos_ + 4 > source_.size()) return false;
        value = 0;
        for (int i = 0; i < 4; ++i) {
            char c = source_[pos_++];
            value <<= 4;
            if (c >= '0' && c <= '9') value |= static_cast<uint32_t>(c - '0');
            else if (c >= 'a' && c <= 'f') value |= static_cast<uint32_t>(c - 'a' + 10);
            else if (c >= 'A' && c <= 'F') value |= static_cast<uint32_t>(c - 'A' + 10);
            else return false;
        }
        return true;
    }

    bool parse_string(std::string& out) {
        if (!consume('"')) return false;
        while (pos_ < source_.size()) {
            unsigned char c = static_cast<unsigned char>(source_[pos_++]);
            if (c == '"') return true;
            if (c < 0x20) return false;
            if (c != '\\') {
                out.push_back(static_cast<char>(c));
                continue;
            }
            if (pos_ >= source_.size()) return false;
            char esc = source_[pos_++];
            switch (esc) {
                case '"': out.push_back('"'); break;
                case '\\': out.push_back('\\'); break;
                case '/': out.push_back('/'); break;
                case 'b': out.push_back('\b'); break;
                case 'f': out.push_back('\f'); break;
                case 'n': out.push_back('\n'); break;
                case 'r': out.push_back('\r'); break;
                case 't': out.push_back('\t'); break;
                case 'u': {
                    uint32_t cp = 0;
                    if (!hex4(cp)) return false;
                    if (cp >= 0xD800 && cp <= 0xDBFF) {
                        if (pos_ + 1 >= source_.size() || source_[pos_] != '\\' ||
                            source_[pos_ + 1] != 'u') {
                            return false;
                        }
                        pos_ += 2;
                        uint32_t low = 0;
                        if (!hex4(low) || low < 0xDC00 || low > 0xDFFF) return false;
                        cp = 0x10000 + ((cp - 0xD800) << 10) + (low - 0xDC00);
                    } else if (cp >= 0xDC00 && cp <= 0xDFFF) {
                        return false;
                    }
                    append_utf8(out, cp);
                    break;
                }
                default: return false;
            }
        }
        return false;
    }

    bool parse_number(JsonValue& out) {
        size_t start = pos_;
        if (pos_ < source_.size() && source_[pos_] == '-') ++pos_;
        if (pos_ >= source_.size()) return false;
        if (source_[pos_] == '0') {
            ++pos_;
        } else if (std::isdigit(static_cast<unsigned char>(source_[pos_]))) {
            while (pos_ < source_.size() &&
                   std::isdigit(static_cast<unsigned char>(source_[pos_]))) ++pos_;
        } else {
            return false;
        }
        if (pos_ < source_.size() && source_[pos_] == '.') {
            ++pos_;
            if (pos_ >= source_.size() ||
                !std::isdigit(static_cast<unsigned char>(source_[pos_]))) return false;
            while (pos_ < source_.size() &&
                   std::isdigit(static_cast<unsigned char>(source_[pos_]))) ++pos_;
        }
        if (pos_ < source_.size() && (source_[pos_] == 'e' || source_[pos_] == 'E')) {
            ++pos_;
            if (pos_ < source_.size() && (source_[pos_] == '+' || source_[pos_] == '-')) ++pos_;
            if (pos_ >= source_.size() ||
                !std::isdigit(static_cast<unsigned char>(source_[pos_]))) return false;
            while (pos_ < source_.size() &&
                   std::isdigit(static_cast<unsigned char>(source_[pos_]))) ++pos_;
        }
        try {
            out = JsonValue();
            out.type = JsonValue::Type::Number;
            out.number = std::stod(source_.substr(start, pos_ - start));
            return true;
        } catch (...) {
            return false;
        }
    }

    bool parse_literal(const char* literal, JsonValue& out, JsonValue::Type type,
                       bool boolean = false) {
        size_t length = std::string(literal).size();
        if (source_.compare(pos_, length, literal) != 0) return false;
        pos_ += length;
        out = JsonValue();
        out.type = type;
        out.boolean = boolean;
        return true;
    }

    bool parse_array(JsonValue& out) {
        if (!consume('[')) return false;
        out = JsonValue();
        out.type = JsonValue::Type::Array;
        skip_ws();
        if (pos_ < source_.size() && source_[pos_] == ']') { ++pos_; return true; }
        while (true) {
            JsonValue item;
            if (!parse_value(item)) return false;
            out.array.push_back(std::move(item));
            if (!consume(',')) break;
        }
        return consume(']');
    }

    bool parse_object(JsonValue& out) {
        if (!consume('{')) return false;
        out = JsonValue();
        out.type = JsonValue::Type::Object;
        skip_ws();
        if (pos_ < source_.size() && source_[pos_] == '}') { ++pos_; return true; }
        while (true) {
            std::string key;
            if (!parse_string(key)) return false;
            if (!consume(':')) return false;
            JsonValue value;
            if (!parse_value(value)) return false;
            out.object[key] = std::make_shared<JsonValue>(std::move(value));
            if (!consume(',')) break;
        }
        return consume('}');
    }

    bool parse_value(JsonValue& out) {
        skip_ws();
        if (pos_ >= source_.size()) return false;
        char c = source_[pos_];
        if (c == '"') {
            std::string text;
            if (!parse_string(text)) return false;
            out = JsonValue();
            out.type = JsonValue::Type::String;
            out.text = std::move(text);
            return true;
        }
        if (c == '{') return parse_object(out);
        if (c == '[') return parse_array(out);
        if (c == '-' || std::isdigit(static_cast<unsigned char>(c))) return parse_number(out);
        if (c == 't') return parse_literal("true", out, JsonValue::Type::Bool, true);
        if (c == 'f') return parse_literal("false", out, JsonValue::Type::Bool, false);
        if (c == 'n') return parse_literal("null", out, JsonValue::Type::Null);
        return false;
    }
};

inline std::string quote(const std::string& value) {
    std::string out = "\"";
    for (unsigned char c : value) {
        switch (c) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\b': out += "\\b"; break;
            case '\f': out += "\\f"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (c < 0x20) {
                    static const char* digits = "0123456789abcdef";
                    out += "\\u00";
                    out.push_back(digits[c >> 4]);
                    out.push_back(digits[c & 0xF]);
                } else {
                    out.push_back(static_cast<char>(c));
                }
        }
    }
    out.push_back('"');
    return out;
}

} // namespace kylin_cloud_detail
