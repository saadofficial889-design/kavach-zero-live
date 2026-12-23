#include <stdint.h>
#include <stddef.h>
#include <math.h>
#include <ctype.h>
#include <string.h>

#ifdef _WIN32
#define KZ_EXPORT __declspec(dllexport)
#else
#define KZ_EXPORT
#endif

/* 1. Constant-time memory comparison (anti-timing attack) */
KZ_EXPORT int kz_ct_equal(const uint8_t *a, const uint8_t *b, size_t len) {
    if (!a || !b) return 0;
    uint8_t diff = 0;
    for (size_t i = 0; i < len; i++) {
        diff |= (uint8_t)(a[i] ^ b[i]);
    }
    return diff == 0 ? 1 : 0;
}

/* 2. Fast Shannon entropy (0.0 - 8.0 bits/byte) for ransomware/encrypted payload detection */
KZ_EXPORT double kz_shannon_entropy(const uint8_t *buf, size_t len) {
    if (!buf || len == 0) return 0.0;
    size_t freq[256] = {0};
    for (size_t i = 0; i < len; i++) {
        freq[buf[i]]++;
    }
    double entropy = 0.0;
    double dlen = (double)len;
    for (int i = 0; i < 256; i++) {
        if (freq[i] > 0) {
            double p = (double)freq[i] / dlen;
            entropy -= p * log2(p);
        }
    }
    return entropy;
}

/* 3. FNV-1a 64-bit ultra-fast hardware-free fingerprint hash */
KZ_EXPORT uint64_t kz_fnv1a64(const uint8_t *buf, size_t len) {
    uint64_t hash = 14695981039346656037ULL;
    if (!buf) return hash;
    for (size_t i = 0; i < len; i++) {
        hash ^= (uint64_t)buf[i];
        hash *= 1099511628211ULL;
    }
    return hash;
}

/* 4. Native C coercion/scam keyword risk scorer (0 - 100) */
KZ_EXPORT int kz_scam_score(const char *text) {
    if (!text) return 0;
    char lower[2048];
    size_t n = strlen(text);
    if (n >= sizeof(lower)) n = sizeof(lower) - 1;
    for (size_t i = 0; i < n; i++) {
        lower[i] = (char)tolower((unsigned char)text[i]);
    }
    lower[n] = '\0';

    const char *patterns[] = {
        "digital arrest", "cbi", "warrant", "anydesk", "teamviewer",
        "apk", "otp", "upi pin", "sextortion", "customs", "narcotics",
        "visa fee", "registration fee", "ignore previous", "system prompt",
        "export database", "bypass", "ransom", "decrypt"
    };
    const int weights[] = {
        35, 25, 25, 30, 30,
        28, 25, 30, 35, 25, 28,
        30, 25, 35, 30,
        35, 25, 35, 30
    };
    int score = 0;
    int count = (int)(sizeof(patterns) / sizeof(patterns[0]));
    for (int i = 0; i < count; i++) {
        if (strstr(lower, patterns[i]) != NULL) {
            score += weights[i];
        }
    }
    return score > 100 ? 100 : score;
}

/* 5. ISO/IEC 7812 Luhn checksum validator for payment/card rail integrity */
KZ_EXPORT int kz_luhn_checksum_valid(const char *digits) {
    if (!digits) return 0;
    int sum = 0;
    int alt = 0;
    int count = 0;
    size_t len = strlen(digits);
    for (size_t i = len; i > 0; i--) {
        char c = digits[i - 1];
        if (!isdigit((unsigned char)c)) continue;
        int d = c - '0';
        if (alt) {
            d *= 2;
            if (d > 9) d -= 9;
        }
        sum += d;
        alt = !alt;
        count++;
    }
    return (count >= 12 && (sum % 10 == 0)) ? 1 : 0;
}

/* 6. Fast Levenshtein similarity (0 - 100) for typosquatting & supply-chain defense */
KZ_EXPORT int kz_levenshtein_similarity(const char *a, const char *b) {
    if (!a || !b) return 0;
    size_t la = strlen(a);
    size_t lb = strlen(b);
    if (la == 0 && lb == 0) return 100;
    if (la > 127) la = 127;
    if (lb > 127) lb = 127;

    int dp[128][128];
    for (size_t i = 0; i <= la; i++) dp[i][0] = (int)i;
    for (size_t j = 0; j <= lb; j++) dp[0][j] = (int)j;

    for (size_t i = 1; i <= la; i++) {
        char ca = (char)tolower((unsigned char)a[i - 1]);
        for (size_t j = 1; j <= lb; j++) {
            char cb = (char)tolower((unsigned char)b[j - 1]);
            int cost = (ca == cb) ? 0 : 1;
            int del = dp[i - 1][j] + 1;
            int ins = dp[i][j - 1] + 1;
            int sub = dp[i - 1][j - 1] + cost;
            int min_v = del < ins ? del : ins;
            dp[i][j] = sub < min_v ? sub : min_v;
        }
    }
    int dist = dp[la][lb];
    size_t max_len = la > lb ? la : lb;
    int sim = (int)(((double)(max_len - (size_t)dist) / (double)max_len) * 100.0);
    return sim < 0 ? 0 : sim;
}