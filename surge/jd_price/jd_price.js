/**
 * 京东历史比价（Surge 专用优化版）
 *
 * 改编自：https://raw.githubusercontent.com/wf021325/qx/master/js/jd_price.js
 * 使用方式：
 *   1. 安装配套的 jd_price.sgmodule 并开启 MITM。
 *   2. 首次使用打开【慢慢买】App，点击【我的】，待弹出「获取 CK 成功」提示即可。
 *   3. 打开【京东】App 进入商品页面并点击【详情】，顶部自动展示历史价格表格。
 *
 * 模块参数（通过 $argument 传入，形如 version=V1&cache_ttl=60&notify_error=true）：
 *   - version      : 慢慢买接口版本，V1（3 次请求，默认）或 V2（4 次请求）；未传时回退读取持久化键 mmb_v
 *   - cache_ttl    : 单品比价本地缓存时间（分钟），默认 60，填 0 关闭缓存
 *   - notify_error : 查询失败时是否发送系统通知，默认 true
 *   - debug        : 是否输出详细调试日志，默认 false
 *
 * 持久化存储键：
 *   - manmanbuy_val  : 慢慢买请求凭证（兼容原脚本 / BoxJS）
 *   - mmb_v          : 可选的接口版本覆盖（V1 / V2，兼容原脚本）
 *   - jd_price_cache : 单品历史价格 LRU 缓存
 */
'use strict';

const APP_NAME = '京东比价';
const PATH_JD_DETAIL = '/product/graphext/';
const PATH_MMB_MENU = '/baoliao/center/menu';
const CK_STORE_KEY = 'manmanbuy_val';
const VERSION_STORE_KEY = 'mmb_v';
const CACHE_STORE_KEY = 'jd_price_cache';

const SECRET_KEY = '3E41D1331F5DDAFCD0A38FE2D52FF66F';
const MMB_UA =
    'Mozilla/5.0 (iPhone; CPU iPhone OS 15_6_1 like Mac OS X) ' +
    'AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 - mmbWebBrowse - ios';

const REQUEST_TIMEOUT_SEC = 6;
const CACHE_MAX_ENTRIES = 50;
const VOLATILE_CK_KEYS = new Set(['c_ctrl', 'methodName', 'level', 't', 'token']);
const INCLUDED_PRICE_NAMES = new Set([
    '当前到手价',
    '历史最低价',
    '618价格',
    '双11价格',
    '30天最低价',
    '60天最低价',
    '180天最低价',
]);

const config = loadConfig();
let cachedCk = null;

// ============================================================================
// 配置与日志
// ============================================================================

function loadConfig() {
    const args = typeof $argument === 'string' && $argument.trim()
        ? parseQueryString($argument.trim())
        : {};

    const cleanArg = (key) => {
        const val = args[key];
        if (typeof val !== 'string') return '';
        const trimmed = val.trim();
        if (!trimmed || /^\{\{\{.*\}\}\}$/.test(trimmed)) return '';
        return trimmed;
    };

    const rawVersion = (cleanArg('version') || readStore(VERSION_STORE_KEY) || 'V1').toUpperCase();
    const version = rawVersion === 'V2' ? 'V2' : 'V1';

    const rawTtl = cleanArg('cache_ttl');
    let cacheTtlMin = 60;
    if (rawTtl !== '') {
        const parsed = Number(rawTtl);
        if (Number.isFinite(parsed) && parsed >= 0) {
            cacheTtlMin = parsed;
        }
    }

    const rawNotify = cleanArg('notify_error').toLowerCase();
    const notifyError = rawNotify !== 'false' && rawNotify !== '0';

    const rawDebug = cleanArg('debug').toLowerCase();
    const debug = rawDebug === 'true' || rawDebug === '1';

    return {
        version,
        cacheTtlMs: Math.round(cacheTtlMin * 60 * 1000),
        notifyError,
        debug,
    };
}

function debugLog(...args) {
    if (config.debug) {
        console.log(`[${APP_NAME}] ${args.join(' ')}`);
    }
}

function logError(context, err) {
    const msg = err instanceof Error ? err.message : String(err);
    console.log(`[${APP_NAME}] ${context}: ${msg}`);
}

function readStore(key) {
    try {
        const val = $persistentStore.read(key);
        return typeof val === 'string' ? val : '';
    } catch {
        return '';
    }
}

function writeStore(value, key) {
    try {
        return Boolean($persistentStore.write(String(value), key));
    } catch {
        return false;
    }
}

// ============================================================================
// 慢慢买 CK 捕获与管理
// ============================================================================

function handleCaptureCk() {
    const rawBody = typeof $request.body === 'string' ? $request.body.trim() : '';
    if (!rawBody) {
        debugLog('捕获 CK 跳过：请求体为空');
        return;
    }

    const parsed = parseQueryString(rawBody);
    if (!parsed.c_mmbDevId) {
        debugLog('捕获 CK 跳过：请求体缺少 c_mmbDevId');
        return;
    }

    const cleanedParams = stripVolatileKeys(parsed);
    const normalizedNew = serializeSortedParams(cleanedParams);

    const prevRaw = readStore(CK_STORE_KEY);
    const prevNormalized = prevRaw
        ? serializeSortedParams(stripVolatileKeys(parseQueryString(prevRaw)))
        : '';

    if (prevRaw !== normalizedNew) {
        const ok = writeStore(normalizedNew, CK_STORE_KEY);
        if (!ok) {
            console.log(`[${APP_NAME}] 持久化保存 CK 失败`);
            return;
        }
    }

    if (!prevNormalized) {
        console.log(`[${APP_NAME}] 首次获取慢慢买 CK 成功`);
        $notification.post(
            APP_NAME,
            '获取 CK 成功 🎉',
            '慢慢买凭证已保存，现在可以正常使用京东比价'
        );
    } else if (prevNormalized !== normalizedNew) {
        console.log(`[${APP_NAME}] 慢慢买 CK 已更新`);
        $notification.post(
            APP_NAME,
            '更新 CK 成功 🎉',
            '慢慢买凭证已自动刷新'
        );
    } else {
        debugLog('慢慢买 CK 未变化，跳过重复通知');
    }
}

function getCkParams() {
    if (cachedCk) return cachedCk;

    const raw = readStore(CK_STORE_KEY).trim();
    if (!raw) {
        const err = new Error('请先打开【慢慢买】App，点击【我的】获取 CK');
        err.code = 'NO_CK';
        throw err;
    }

    const parsed = parseQueryString(raw);
    if (!parsed.c_mmbDevId) {
        const err = new Error('慢慢买 CK 格式异常，请重新打开【慢慢买】App 点击【我的】重新获取');
        err.code = 'INVALID_CK';
        throw err;
    }

    cachedCk = stripVolatileKeys(parsed);
    return cachedCk;
}

function stripVolatileKeys(params) {
    const cleaned = {};
    for (const key of Object.keys(params)) {
        if (!VOLATILE_CK_KEYS.has(key)) {
            cleaned[key] = params[key];
        }
    }
    return cleaned;
}

function serializeSortedParams(params) {
    return Object.keys(params)
        .sort()
        .map((key) => `${encodeURIComponent(key)}=${encodeURIComponent(String(params[key] ?? ''))}`)
        .join('&');
}

// ============================================================================
// 京东商品详情页处理与比价流程
// ============================================================================

async function handleJdDetail(url) {
    if (typeof $response === 'undefined' || !$response) {
        return {};
    }

    const status = $response.status ?? $response.statusCode;
    if (status && status !== 200) {
        debugLog(`跳过非 200 响应：status=${status}`);
        return {};
    }

    const responseBody = $response.body;
    if (typeof responseBody !== 'string' || !responseBody) {
        return {};
    }

    if (responseBody.includes('mmb-price-card')) {
        return {};
    }

    const match = url.match(/\/product\/graphext\/(\d+)\.html/i);
    if (!match) {
        return {};
    }

    const skuId = match[1];
    const jdUrl = `https://item.jd.com/${skuId}.html`;
    const mmbDeepLink = buildMmbDeepLink(jdUrl);

    if (config.cacheTtlMs > 0) {
        const hit = readPriceCache(skuId);
        if (hit) {
            debugLog(`命中缓存：sku=${skuId}`);
            const html = renderPriceHtml(hit.list, mmbDeepLink, { cachedAt: hit.ts });
            return { body: injectHtmlIntoBody(responseBody, html) };
        }
    }

    try {
        const priceList = await fetchPriceList(jdUrl, config.version);
        if (config.cacheTtlMs > 0 && priceList.length > 0) {
            writePriceCache(skuId, priceList);
        }
        const html = renderPriceHtml(priceList, mmbDeepLink);
        return { body: injectHtmlIntoBody(responseBody, html) };
    } catch (err) {
        logError(`查询失败 (sku=${skuId})`, err);
        const message = err instanceof Error ? err.message : String(err || '未知错误');

        if (config.notifyError) {
            if (err && err.code === 'NO_CK') {
                $notification.post(
                    APP_NAME,
                    '请先打开【慢慢买】App',
                    '点击【我的】获取 CK 后即可正常比价',
                    { action: 'open-url', url: 'manmanbuy://' }
                );
            } else {
                $notification.post(
                    '京东比价出现错误',
                    '点击此处打开慢慢买检查',
                    message,
                    { action: 'open-url', url: mmbDeepLink }
                );
            }
        }

        const errHtml = renderErrorHtml(message, mmbDeepLink);
        return { body: injectHtmlIntoBody(responseBody, errHtml) };
    }
}

async function fetchPriceList(jdUrl, version) {
    let link = jdUrl;
    let stteId;

    if (version === 'V2') {
        const parse = checkRes(await getStteId(jdUrl), '获取 stteId [V2]');
        link = parse.result?.link;
        stteId = parse.result?.stteId;
        if (!link || stteId === undefined || stteId === null || stteId === '') {
            throw new Error('慢慢买解析商品链接失败 [V2]');
        }
    }

    const basic = checkRes(await getSpbh(link, stteId, version), `获取商品编号 [${version}]`);
    const itemUrl = basic.result?.url;
    const spbh = basic.result?.spbh;
    if (!itemUrl || !spbh) {
        return [];
    }

    const historyTrend = checkRes(await getHistoryTrend(itemUrl, spbh), '获取价格趋势');
    const trendData = historyTrend.result?.trend;
    if (!trendData) {
        return [];
    }

    const remarkRes = checkRes(await getPriceRemark(trendData), '获取价格备注');
    const detailList = remarkRes.remark?.ListPriceDetail;
    if (!Array.isArray(detailList)) {
        return [];
    }

    return detailList.filter((item) => item && INCLUDED_PRICE_NAMES.has(item.Name));
}

function checkRes(res, desc) {
    if (!res || typeof res !== 'object') {
        throw new Error(`${desc}返回数据异常`);
    }
    if (res.ok !== 1) {
        debugLog(`${desc} 接口错误响应:`, JSON.stringify(res));
        throw new Error(`慢慢买提示：${res.msg || `${desc}失败`}`);
    }
    return res;
}

// ============================================================================
// 慢慢买接口请求与签名
// ============================================================================

async function mmbRequest(params, url) {
    const ck = getCkParams();
    const requestBody = {
        ...ck,
        ...params,
        t: String(Date.now()),
    };
    requestBody.token = signMmbParams(requestBody);

    const payloadStr = jsonToQueryString(requestBody);
    const headers = {
        'Content-Type': 'application/x-www-form-urlencoded;charset=utf-8',
        'User-Agent': MMB_UA,
    };

    return await httpPost(url, headers, payloadStr, REQUEST_TIMEOUT_SEC);
}

function signMmbParams(params) {
    const canonical = jsonToCustomString(params);
    return md5(encodeURIComponent(SECRET_KEY + canonical + SECRET_KEY)).toUpperCase();
}

function getStteId(searchKey) {
    return mmbRequest(
        {
            methodName: 'commonMethod',
            searchKey,
            scene: 'TrendHomeUnInput',
            c_ctrl: 'Tabs',
        },
        'https://apapia-common.manmanbuy.com/SiteCommand/parse'
    );
}

function getSpbh(link, stteId, version) {
    const base = 'https://apapia-history-weblogic.manmanbuy.com/basic';
    const url = version === 'V2' ? `${base}/v2/getItemBasicInfo` : `${base}/getItemBasicInfo`;
    const payload = {
        methodName: 'getHistoryInfoJava',
        searchKey: link,
        c_ctrl: 'Tabs',
    };
    if (version === 'V2') {
        payload.stteId = stteId;
    }
    return mmbRequest(payload, url);
}

function getHistoryTrend(link, spbh) {
    return mmbRequest(
        {
            methodName: 'getHistoryTrend2021',
            url: link,
            spbh,
            c_ctrl: 'TrendDetailScene',
            callPos: 'trend_detail',
            currentScene: 'TrendDetailRecent',
            eventName: '查询商品历史价格',
            pagecFrom: 'TrendHomeUnInput',
            chartStyleTest: 'testA',
        },
        'https://apapia-history-weblogic.manmanbuy.com/history/v2/getHistoryTrend'
    );
}

function getPriceRemark(jiagequshiyh) {
    return mmbRequest(
        {
            methodName: 'priceRemarkJava',
            jiagequshiyh,
            c_ctrl: 'TrendDetailScene',
        },
        'https://apapia-history-weblogic.manmanbuy.com/history/priceRemark'
    );
}

function httpPost(url, headers, body, timeoutSec) {
    return new Promise((resolve, reject) => {
        let settled = false;
        const finish = (fn, value) => {
            if (settled) return;
            settled = true;
            fn(value);
        };

        // 注意：Surge JSC 引擎不提供 clearTimeout，脚本调用 $done() 后系统会自动清理所有挂起定时器
        setTimeout(() => {
            finish(reject, new Error(`请求超时（${timeoutSec}s）`));
        }, (timeoutSec + 1) * 1000);

        $httpClient.post({ url, headers, body, timeout: timeoutSec }, (error, response, data) => {
            if (error) {
                const msg = typeof error === 'string'
                    ? error
                    : (error.message || JSON.stringify(error));
                finish(reject, new Error(`网络请求失败：${msg}`));
                return;
            }

            const status = response?.status ?? response?.statusCode;
            if (status && (status < 200 || status >= 300)) {
                finish(reject, new Error(`慢慢买接口响应异常（HTTP ${status}）`));
                return;
            }

            const text = typeof data === 'string' ? data : (response?.body ?? '');
            try {
                finish(resolve, JSON.parse(text));
            } catch {
                finish(reject, new Error('慢慢买接口返回非 JSON 数据'));
            }
        });
    });
}

// ============================================================================
// 本地 LRU 缓存（减少重复请求与触发风控概率）
// ============================================================================

function loadCacheMap() {
    const raw = readStore(CACHE_STORE_KEY);
    if (!raw) return {};
    try {
        const parsed = JSON.parse(raw);
        return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : {};
    } catch {
        return {};
    }
}

function readPriceCache(skuId) {
    const map = loadCacheMap();
    const entry = map[skuId];
    if (!entry || typeof entry.ts !== 'number' || !Array.isArray(entry.list)) {
        return null;
    }
    if (Date.now() - entry.ts >= config.cacheTtlMs) {
        return null;
    }
    return entry;
}

function writePriceCache(skuId, list) {
    const now = Date.now();
    const map = loadCacheMap();
    map[skuId] = {
        ts: now,
        list: list.map((item) => ({
            Name: item.Name ?? '',
            Date: item.Date ?? '',
            Price: item.Price ?? '',
            Difference: item.Difference ?? '',
        })),
    };

    const validEntries = Object.entries(map)
        .filter(([, v]) => v && typeof v.ts === 'number' && now - v.ts < config.cacheTtlMs)
        .sort((a, b) => b[1].ts - a[1].ts)
        .slice(0, CACHE_MAX_ENTRIES);

    const pruned = {};
    for (const [k, v] of validEntries) {
        pruned[k] = v;
    }
    writeStore(JSON.stringify(pruned), CACHE_STORE_KEY);
}

// ============================================================================
// HTML 渲染与注入
// ============================================================================

function buildMmbDeepLink(jdUrl) {
    const encoded = encodeURIComponent(jdUrl);
    return (
        "manmanbuy://?type=func&value=MainUtils.openWin(%7Bname%3A'TrendDetailScene'," +
        `navi%3Anavigation%2CpageParam%3A%7BsearchKey%3A'${encoded}'%2CsceneFrom%3A'mmbwx'%7D%7D)`
    );
}

function injectHtmlIntoBody(pageHtml, snippet) {
    const bodyTagRe = /<body\b[^>]*>/i;
    if (bodyTagRe.test(pageHtml)) {
        return pageHtml.replace(bodyTagRe, (match) => `${match}${snippet}`);
    }
    return `${snippet}${pageHtml}`;
}

function renderPriceHtml(priceList, mmbDeepLink, meta = {}) {
    const today = formatDate(new Date());
    const cacheTag = meta.cachedAt
        ? `<span class="mmb-badge">缓存 ${escapeHtml(formatTime(new Date(meta.cachedAt)))}</span>`
        : '';

    let bodyContent;
    if (!priceList.length) {
        bodyContent =
            '<div class="mmb-empty">暂无该商品历史价格记录，可点击右上角在慢慢买中查看</div>';
    } else {
        const rows = priceList
            .map((item) => {
                const name = String(item.Name ?? '');
                const price = String(item.Price ?? '');
                let date = String(item.Date ?? '');
                let diff = String(item.Difference ?? '');

                if (name === '当前到手价') {
                    date = today;
                    diff = '仅供参考';
                } else {
                    date = date || '-';
                }

                let diffClass = '';
                if (diff.startsWith('↑')) diffClass = 'up';
                else if (diff.startsWith('↓')) diffClass = 'down';

                return (
                    '<tr>' +
                    `<td>${escapeHtml(name)}</td>` +
                    `<td class="mmb-num">${escapeHtml(date)}</td>` +
                    `<td class="mmb-num">${escapeHtml(price)}</td>` +
                    `<td class="mmb-diff ${diffClass}">${escapeHtml(diff)}</td>` +
                    '</tr>'
                );
            })
            .join('');

        bodyContent =
            '<table class="mmb-price-table">' +
            '<thead><tr><th>类型</th><th>日期</th><th>价格</th><th>差价</th></tr></thead>' +
            `<tbody>${rows}</tbody>` +
            '</table>';
    }

    return (
        '<div class="mmb-price-card">' +
        '<div class="mmb-header">' +
        `<div class="mmb-title">历史价格${cacheTag}</div>` +
        `<a class="mmb-link" href="${escapeHtml(mmbDeepLink)}">慢慢买趋势 ↗</a>` +
        '</div>' +
        bodyContent +
        '</div>' +
        '<style>' +
        '.mmb-price-card,.mmb-price-card *{box-sizing:border-box;font-family:"PingFang SC","Helvetica Neue",Helvetica,Arial,sans-serif;}' +
        '.mmb-price-card{max-width:800px;margin:10px auto;padding:10px;font-size:13px;background:#fff9f9;color:#333;border-radius:12px;overflow:hidden;box-shadow:0 2px 8px rgba(0,0,0,0.06);}' +
        '.mmb-header{display:flex;align-items:center;justify-content:space-between;margin:0 2px 8px;}' +
        '.mmb-title{font-size:14px;font-weight:700;color:#222;display:flex;align-items:center;gap:6px;}' +
        '.mmb-badge{font-size:11px;font-weight:500;color:#666;background:#f2e6e6;padding:1px 6px;border-radius:999px;}' +
        '.mmb-link{font-size:12px;font-weight:600;color:#e61a23;text-decoration:none;}' +
        '.mmb-empty{padding:14px 10px;text-align:center;color:#666;background:#fff;border-radius:8px;font-size:13px;}' +
        '.mmb-price-table{width:100%;border-collapse:separate;border-spacing:0;border-radius:8px;overflow:hidden;background:#fff;}' +
        '.mmb-price-table th{background:#e61a23;color:#fff;padding:10px 8px;text-align:left;font-weight:700;white-space:nowrap;}' +
        '.mmb-price-table td{padding:10px 8px;border-bottom:1px solid #eee;font-weight:600;vertical-align:middle;}' +
        '.mmb-price-table tbody tr:last-child td{border-bottom:none;}' +
        '.mmb-num{font-variant-numeric:tabular-nums;white-space:nowrap;}' +
        '.mmb-diff{white-space:nowrap;color:#666;}' +
        '.mmb-diff.up{color:#c91623;}' +
        '.mmb-diff.down{color:#00a854;}' +
        '@media (prefers-color-scheme:dark){' +
        '.mmb-price-card{background:#1f1f23;color:#e8e8ec;box-shadow:0 2px 8px rgba(0,0,0,0.35);}' +
        '.mmb-title{color:#f2f2f5;}' +
        '.mmb-badge{background:#33333a;color:#b8b8c2;}' +
        '.mmb-empty,.mmb-price-table{background:#28282e;color:#e8e8ec;}' +
        '.mmb-price-table td{border-bottom-color:#3a3a42;}' +
        '.mmb-diff{color:#a8a8b3;}' +
        '.mmb-diff.up{color:#ff5c66;}' +
        '.mmb-diff.down{color:#34d399;}' +
        '}' +
        '</style>'
    );
}

function renderErrorHtml(message, mmbDeepLink) {
    return (
        '<div class="mmb-price-card mmb-error-card">' +
        `<div class="mmb-error-text"><strong>${escapeHtml(message)}</strong></div>` +
        `<a class="mmb-error-link" href="${escapeHtml(mmbDeepLink)}">打开慢慢买检查 ↗</a>` +
        '</div>' +
        '<style>' +
        '.mmb-error-card{max-width:92%;margin:14px auto;padding:14px 16px;background:#fff;color:#d32f2f;border:1.5px solid #f44336;border-radius:12px;font-size:14px;line-height:1.5;text-align:left;box-shadow:0 2px 6px rgba(0,0,0,0.06);font-family:"PingFang SC","Helvetica Neue",Helvetica,Arial,sans-serif;}' +
        '.mmb-error-link{display:inline-block;margin-top:8px;font-size:13px;font-weight:600;color:#e61a23;text-decoration:none;}' +
        '@media (prefers-color-scheme:dark){.mmb-error-card{background:#2a1d1f;color:#ff8086;border-color:#d94848;}.mmb-error-link{color:#ff6b72;}}' +
        '</style>'
    );
}

// ============================================================================
// 工具函数（编码、日期、纯 JS MD5）
// ============================================================================

function formatDate(date) {
    const y = date.getFullYear();
    const m = String(date.getMonth() + 1).padStart(2, '0');
    const d = String(date.getDate()).padStart(2, '0');
    return `${y}-${m}-${d}`;
}

function formatTime(date) {
    const h = String(date.getHours()).padStart(2, '0');
    const m = String(date.getMinutes()).padStart(2, '0');
    return `${h}:${m}`;
}

function escapeHtml(str) {
    return String(str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function safeDecodeURIComponent(str) {
    try {
        return decodeURIComponent(str);
    } catch {
        return str;
    }
}

function parseQueryString(queryString) {
    const result = {};
    if (!queryString) return result;
    const pairs = queryString.split('&');
    for (let i = 0; i < pairs.length; i++) {
        const pair = pairs[i];
        if (!pair) continue;
        const eqIdx = pair.indexOf('=');
        const rawKey = eqIdx === -1 ? pair : pair.slice(0, eqIdx);
        const rawVal = eqIdx === -1 ? '' : pair.slice(eqIdx + 1);
        const key = safeDecodeURIComponent(rawKey);
        if (!key) continue;
        result[key] = safeDecodeURIComponent(rawVal);
    }
    return result;
}

function jsonToQueryString(obj) {
    return Object.keys(obj)
        .filter((key) => obj[key] !== undefined && obj[key] !== null)
        .map((key) => `${encodeURIComponent(key)}=${encodeURIComponent(String(obj[key]))}`)
        .join('&');
}

function jsonToCustomString(obj) {
    return Object.keys(obj)
        .filter((key) => {
            const val = obj[key];
            return val !== '' && val !== null && val !== undefined && key.toLowerCase() !== 'token';
        })
        .sort()
        .map((key) => `${key.toUpperCase()}${String(obj[key]).toUpperCase()}`)
        .join('');
}

// RFC 1321 UTF-8 MD5（零外部依赖，严格模式安全，替代 8.5 KB 的 CryptoJS）
function utf8Bytes(str) {
    const bytes = [];
    for (let i = 0; i < str.length; i++) {
        let code = str.charCodeAt(i);
        if (code < 0x80) {
            bytes.push(code);
        } else if (code < 0x800) {
            bytes.push(0xc0 | (code >> 6), 0x80 | (code & 0x3f));
        } else if (code >= 0xd800 && code <= 0xdbff && i + 1 < str.length) {
            const next = str.charCodeAt(++i);
            const cp = ((code - 0xd800) << 10) + (next - 0xdc00) + 0x10000;
            bytes.push(
                0xf0 | (cp >> 18),
                0x80 | ((cp >> 12) & 0x3f),
                0x80 | ((cp >> 6) & 0x3f),
                0x80 | (cp & 0x3f)
            );
        } else {
            bytes.push(0xe0 | (code >> 12), 0x80 | ((code >> 6) & 0x3f), 0x80 | (code & 0x3f));
        }
    }
    return bytes;
}

const MD5_S = [
    7, 12, 17, 22, 7, 12, 17, 22, 7, 12, 17, 22, 7, 12, 17, 22,
    5, 9, 14, 20, 5, 9, 14, 20, 5, 9, 14, 20, 5, 9, 14, 20,
    4, 11, 16, 23, 4, 11, 16, 23, 4, 11, 16, 23, 4, 11, 16, 23,
    6, 10, 15, 21, 6, 10, 15, 21, 6, 10, 15, 21, 6, 10, 15, 21,
];

const MD5_K = Array.from({ length: 64 }, (_, i) => (Math.floor(Math.abs(Math.sin(i + 1)) * 0x100000000) >>> 0));

function md5(input) {
    const bytes = utf8Bytes(String(input));
    const origLen = bytes.length;
    bytes.push(0x80);
    while (bytes.length % 64 !== 56) {
        bytes.push(0);
    }

    const bitLenLow = (origLen << 3) >>> 0;
    const bitLenHigh = Math.floor(origLen / 0x20000000) >>> 0;
    for (let i = 0; i < 4; i++) bytes.push((bitLenLow >>> (i * 8)) & 0xff);
    for (let i = 0; i < 4; i++) bytes.push((bitLenHigh >>> (i * 8)) & 0xff);

    let a0 = 0x67452301;
    let b0 = 0xefcdab89;
    let c0 = 0x98badcfe;
    let d0 = 0x10325476;
    const m = new Uint32Array(16);

    for (let offset = 0; offset < bytes.length; offset += 64) {
        for (let i = 0; i < 16; i++) {
            const j = offset + i * 4;
            m[i] = bytes[j] | (bytes[j + 1] << 8) | (bytes[j + 2] << 16) | (bytes[j + 3] << 24);
        }

        let a = a0;
        let b = b0;
        let c = c0;
        let d = d0;

        for (let i = 0; i < 64; i++) {
            let f;
            let g;
            if (i < 16) {
                f = (b & c) | (~b & d);
                g = i;
            } else if (i < 32) {
                f = (d & b) | (~d & c);
                g = (5 * i + 1) & 15;
            } else if (i < 48) {
                f = b ^ c ^ d;
                g = (3 * i + 5) & 15;
            } else {
                f = c ^ (b | ~d);
                g = (7 * i) & 15;
            }
            const sum = (a + f + MD5_K[i] + m[g]) | 0;
            const s = MD5_S[i];
            const rot = (sum << s) | (sum >>> (32 - s));
            a = d;
            d = c;
            c = b;
            b = (b + rot) | 0;
        }

        a0 = (a0 + a) | 0;
        b0 = (b0 + b) | 0;
        c0 = (c0 + c) | 0;
        d0 = (d0 + d) | 0;
    }

    const words = [a0, b0, c0, d0];
    let hex = '';
    for (let i = 0; i < 4; i++) {
        const w = words[i];
        for (let j = 0; j < 4; j++) {
            hex += ((w >>> (j * 8)) & 0xff).toString(16).padStart(2, '0');
        }
    }
    return hex;
}

// ============================================================================
// 入口调度
// ============================================================================

(async () => {
    let finished = false;
    const done = (result) => {
        if (finished) return;
        finished = true;
        $done(result === undefined ? {} : result);
    };

    try {
        if (typeof $request === 'undefined' || !$request || typeof $request.url !== 'string') {
            done({});
            return;
        }

        const url = $request.url;

        if (url.includes(PATH_MMB_MENU)) {
            handleCaptureCk();
            done({});
            return;
        }

        if (url.includes(PATH_JD_DETAIL)) {
            const result = await handleJdDetail(url);
            done(result);
            return;
        }

        done({});
    } catch (err) {
        logError('未捕获异常', err);
        done({});
    }
})();
