/**
 * Unified Authoritative AI Token & Cost Counter (Schema v2.0.0 — Zero-Dependency ES Module).
 *
 * Designed to run identically across Cloudflare Workers, Node.js 22+, Deno, Bun, and Browsers.
 * Shares canonical references/provider-matrix.json and references/pricing-table.json with token_counter.py.
 */

import defaultProviderMatrix from '../references/provider-matrix.json' with { type: 'json' };
import defaultPricingTable from '../references/pricing-table.json' with { type: 'json' };

export const SCHEMA_VERSION = '2.0.0';
export const CODE_PUNCTUATION = new Set("{}[]()<>=;:,./\\|+-*&^%$#@!~`\"'");

export function getProviderMatrix() {
  return defaultProviderMatrix;
}

export function getPricingTable() {
  return defaultPricingTable;
}

function isCjkChar(ch) {
  const code = ch.charCodeAt(0);
  return (
    (code >= 0x4e00 && code <= 0x9fff) ||
    (code >= 0x3400 && code <= 0x4dbf) ||
    (code >= 0xf900 && code <= 0xfaff) ||
    (code >= 0x3000 && code <= 0x303f) ||
    (code >= 0x3040 && code <= 0x309f) ||
    (code >= 0x30a0 && code <= 0x30ff) ||
    (code >= 0xac00 && code <= 0xd7af) ||
    (code >= 0xff00 && code <= 0xffef)
  );
}

function safeInt(value, fallback = 0) {
  if (value === null || value === undefined || value === '') return fallback;
  const n = Number.parseInt(String(value), 10);
  return Number.isFinite(n) ? n : fallback;
}

function round6(value) {
  const v = Math.max(0, Number(value) || 0);
  return Math.floor(v * 1_000_000 + 0.5) / 1_000_000;
}

export function resolveModelPricing(model = '', pricingTable = defaultPricingTable) {
  const models = pricingTable?.models || {};
  const key = String(model || '').trim().toLowerCase();
  if (!key) return null;
  if (models[key]) return { matched_model: key, ...models[key] };
  const sortedKeys = Object.keys(models).sort((a, b) => b.length - a.length);
  for (const k of sortedKeys) {
    if (
      key.startsWith(`${k}-`) ||
      key.startsWith(`${k}:`) ||
      key.includes(`.${k}`) ||
      key.includes(`/${k}`)
    ) {
      return { matched_model: k, ...models[k] };
    }
  }
  return null;
}

export function estimateCost(
  model = '',
  tokens = {},
  {
    provider = 'generic',
    imageCount = 0,
    usdToTwd = null,
    pricingTable = defaultPricingTable
  } = {}
) {
  const pt = pricingTable || defaultPricingTable;
  const rateTwd = Number.isFinite(Number(usdToTwd)) && Number(usdToTwd) > 0
    ? Number(usdToTwd)
    : Number(pt.default_usd_to_twd || 32.5);
  const effectiveDate = String(pt.effective_date || '');
  const rate = resolveModelPricing(model, pt);
  if (!rate) {
    return {
      priced: false,
      matched_model: null,
      pricing_effective_date: effectiveDate,
      currency: 'USD',
      estimated_usd: 0,
      usd_to_twd: rateTwd,
      estimated_twd: 0,
      breakdown: {
        input_usd: 0,
        cached_input_usd: 0,
        cache_creation_usd: 0,
        output_usd: 0,
        image_fallback_usd: 0
      }
    };
  }

  const prov = String(provider || rate.provider || 'generic').toLowerCase();
  const includesCachedMap = pt.provider_input_includes_cached || {};
  const inputIncludesCached = prov in includesCachedMap ? Boolean(includesCachedMap[prov]) : true;

  const safeInput = Math.max(0, safeInt(tokens.input_tokens));
  let safeCached = Math.max(0, safeInt(tokens.cached_input_tokens));
  let billableInput = safeInput;
  if (inputIncludesCached) {
    safeCached = Math.min(safeInput, safeCached);
    billableInput = Math.max(0, safeInput - safeCached);
  }
  const safeCacheCreate = Math.max(0, safeInt(tokens.cache_creation_tokens));
  const safeOutput = Math.max(0, safeInt(tokens.output_tokens));

  const inputUsd = (billableInput * Number(rate.input || 0)) / 1_000_000;
  const cachedUsd = (safeCached * Number(rate.cached_input ?? rate.input ?? 0)) / 1_000_000;
  const cacheCreateUsd = (safeCacheCreate * Number(rate.cache_creation ?? rate.input ?? 0)) / 1_000_000;
  const outputUsd = (safeOutput * Number(rate.output || 0)) / 1_000_000;
  let imageFallbackUsd = 0;
  if (imageCount > 0 && safeOutput === 0 && rate.per_image_usd) {
    imageFallbackUsd = Number(imageCount) * Number(rate.per_image_usd);
  }

  const totalUsd = round6(inputUsd + cachedUsd + cacheCreateUsd + outputUsd + imageFallbackUsd);
  const totalTwd = round6(totalUsd * rateTwd);
  return {
    priced: true,
    matched_model: rate.matched_model,
    pricing_effective_date: effectiveDate,
    currency: 'USD',
    estimated_usd: totalUsd,
    usd_to_twd: rateTwd,
    estimated_twd: totalTwd,
    breakdown: {
      input_usd: round6(inputUsd),
      cached_input_usd: round6(cachedUsd),
      cache_creation_usd: round6(cacheCreateUsd),
      output_usd: round6(outputUsd),
      image_fallback_usd: round6(imageFallbackUsd)
    }
  };
}

function buildReport({
  mode,
  provider,
  model,
  tier,
  authoritative,
  confidence,
  inputTokens,
  outputTokens = 0,
  cachedInputTokens = 0,
  cacheCreationTokens = 0,
  reasoningTokens = 0,
  totalTokens = null,
  method,
  warnings = [],
  metadata = {},
  imageCount = 0,
  usdToTwd = null,
  pricingTable = defaultPricingTable
}) {
  const tokens = {
    input_tokens: inputTokens,
    output_tokens: outputTokens,
    cached_input_tokens: cachedInputTokens,
    cache_creation_tokens: cacheCreationTokens,
    reasoning_tokens: reasoningTokens,
    total_tokens: totalTokens === null || totalTokens === undefined ? inputTokens + outputTokens : totalTokens
  };
  const cost = estimateCost(model, tokens, { provider, imageCount, usdToTwd, pricingTable });
  return {
    schema_version: SCHEMA_VERSION,
    mode,
    provider,
    model,
    tier,
    authoritative,
    confidence,
    tokens,
    cost,
    method,
    warnings,
    metadata
  };
}

function extractTextFromContent(content) {
  if (content === null || content === undefined) return { text: '', hasMultimodal: false };
  if (typeof content === 'string') return { text: content, hasMultimodal: false };
  if (Array.isArray(content)) {
    const parts = [];
    let hasMultimodal = false;
    for (const item of content) {
      if (typeof item === 'string') {
        parts.push(item);
      } else if (item && typeof item === 'object') {
        const itemType = String(item.type || '').toLowerCase();
        if (['text', 'input_text', 'output_text'].includes(itemType) && 'text' in item) {
          parts.push(String(item.text));
        } else if ('text' in item && !itemType) {
          parts.push(String(item.text));
        } else {
          hasMultimodal = true;
        }
      }
    }
    return { text: parts.join('\n'), hasMultimodal };
  }
  return { text: JSON.stringify(content), hasMultimodal: false };
}

export function normalizePayload({ text = null, payload = null } = {}) {
  const data = payload && typeof payload === 'object' ? { ...payload } : {};
  if (text !== null && text !== undefined && !('messages' in data) && !('text' in data)) {
    data.text = text;
  }
  if (!('messages' in data) && 'text' in data) {
    data.messages = [{ role: 'user', content: String(data.text) }];
  }
  return data;
}

export function flattenPayloadText(payload = {}) {
  const chunks = [];
  let hasMultimodal = false;
  let msgCount = 0;

  if (payload.system) {
    const { text, hasMultimodal: mm } = extractTextFromContent(payload.system);
    if (text) chunks.push(text);
    hasMultimodal = hasMultimodal || mm;
  }

  for (const msg of payload.messages || []) {
    msgCount += 1;
    const { text, hasMultimodal: mm } = extractTextFromContent(msg?.content);
    if (text) chunks.push(text);
    hasMultimodal = hasMultimodal || mm;
  }

  if (payload.tools) {
    chunks.push(JSON.stringify(payload.tools));
  }

  if (!chunks.length && payload.text) {
    chunks.push(String(payload.text));
  }

  return { text: chunks.join('\n'), hasMultimodal, messageCount: msgCount };
}

// ---------------------------------------------------------------------------
// Tier 0: Post-flight Billing Usage Normalization
// ---------------------------------------------------------------------------

export function detectProviderFromUsage(raw = {}) {
  if (!raw || typeof raw !== 'object') return 'generic';
  if ('usageMetadata' in raw || 'promptTokenCount' in raw) return 'google';
  if ('prompt_eval_count' in raw || 'eval_count' in raw) return 'ollama';
  if (raw.meta && typeof raw.meta === 'object' && ('billed_units' in raw.meta || 'tokens' in raw.meta)) {
    return 'cohere';
  }
  const usage = raw.usage && typeof raw.usage === 'object' ? raw.usage : raw;
  if ('inputTokens' in usage || 'outputTokens' in usage) return 'bedrock';
  if ('cache_creation_input_tokens' in usage || 'cache_read_input_tokens' in usage) return 'anthropic';
  if ('prompt_cache_hit_tokens' in usage) return 'deepseek';
  if ('input_tokens' in usage || 'prompt_tokens' in usage) return 'openai';
  return 'generic';
}

export function normalizeUsage(
  raw = {},
  {
    provider = 'auto',
    model = 'unknown',
    imageCount = 0,
    usdToTwd = null,
    pricingTable = defaultPricingTable
  } = {}
) {
  const resolvedProvider = provider === 'auto' ? detectProviderFromUsage(raw) : String(provider).toLowerCase();
  const resolvedModel = model !== 'unknown' ? String(model) : String(raw?.model || 'unknown');
  const costOpts = { imageCount, usdToTwd, pricingTable };

  if (resolvedProvider === 'google') {
    const meta = raw?.usageMetadata && typeof raw.usageMetadata === 'object' ? raw.usageMetadata : raw;
    const inp = safeInt(meta?.promptTokenCount);
    const out = safeInt(meta?.candidatesTokenCount);
    const cached = safeInt(meta?.cachedContentTokenCount);
    const reasoning = safeInt(meta?.thoughtsTokenCount);
    const total = safeInt(meta?.totalTokenCount, inp + out + reasoning);
    return buildReport({
      mode: 'postflight',
      provider: 'google',
      model: resolvedModel,
      tier: 'tier0_usage',
      authoritative: true,
      confidence: 'exact',
      inputTokens: inp,
      outputTokens: out,
      cachedInputTokens: cached,
      reasoningTokens: reasoning,
      totalTokens: total,
      method: 'google.usageMetadata',
      metadata: { currency_basis: 'billing_usage' },
      ...costOpts
    });
  }

  if (resolvedProvider === 'anthropic') {
    const usage = raw?.usage && typeof raw.usage === 'object' ? raw.usage : raw;
    const inp = safeInt(usage?.input_tokens);
    const out = safeInt(usage?.output_tokens);
    const cacheRead = safeInt(usage?.cache_read_input_tokens);
    const cacheCreate = safeInt(usage?.cache_creation_input_tokens);
    const total = inp + cacheRead + cacheCreate + out;
    return buildReport({
      mode: 'postflight',
      provider: 'anthropic',
      model: resolvedModel,
      tier: 'tier0_usage',
      authoritative: true,
      confidence: 'exact',
      inputTokens: inp,
      outputTokens: out,
      cachedInputTokens: cacheRead,
      cacheCreationTokens: cacheCreate,
      totalTokens: total,
      method: 'anthropic.usage',
      metadata: {
        currency_basis: 'billing_usage',
        note: 'Anthropic input_tokens excludes cache_read and cache_creation; total_tokens sums all input and output buckets.'
      },
      ...costOpts
    });
  }

  if (resolvedProvider === 'bedrock') {
    const usage = raw?.usage && typeof raw.usage === 'object' ? raw.usage : raw;
    const inp = safeInt(usage?.inputTokens);
    const out = safeInt(usage?.outputTokens);
    const cacheRead = safeInt(usage?.cacheReadInputTokens);
    const cacheWrite = safeInt(usage?.cacheWriteInputTokens);
    const total = safeInt(usage?.totalTokens, inp + out + cacheRead + cacheWrite);
    return buildReport({
      mode: 'postflight',
      provider: 'bedrock',
      model: resolvedModel,
      tier: 'tier0_usage',
      authoritative: true,
      confidence: 'exact',
      inputTokens: inp,
      outputTokens: out,
      cachedInputTokens: cacheRead,
      cacheCreationTokens: cacheWrite,
      totalTokens: total,
      method: 'bedrock.usage',
      metadata: { currency_basis: 'billing_usage' },
      ...costOpts
    });
  }

  if (resolvedProvider === 'cohere') {
    const meta = raw?.meta && typeof raw.meta === 'object' ? raw.meta : raw;
    const units = meta?.billed_units || meta?.tokens || raw;
    const inp = safeInt(units?.input_tokens);
    const out = safeInt(units?.output_tokens);
    return buildReport({
      mode: 'postflight',
      provider: 'cohere',
      model: resolvedModel,
      tier: 'tier0_usage',
      authoritative: true,
      confidence: 'exact',
      inputTokens: inp,
      outputTokens: out,
      totalTokens: inp + out,
      method: 'cohere.meta.billed_units',
      metadata: { currency_basis: 'billing_usage' },
      ...costOpts
    });
  }

  if (resolvedProvider === 'ollama') {
    const inp = safeInt(raw?.prompt_eval_count);
    const out = safeInt(raw?.eval_count);
    return buildReport({
      mode: 'postflight',
      provider: 'ollama',
      model: resolvedModel,
      tier: 'tier0_usage',
      authoritative: true,
      confidence: 'exact',
      inputTokens: inp,
      outputTokens: out,
      totalTokens: inp + out,
      method: 'ollama.eval_counts',
      metadata: { currency_basis: 'billing_usage' },
      ...costOpts
    });
  }

  const usage = raw?.usage && typeof raw.usage === 'object' ? raw.usage : raw;
  let inp = 0;
  let out = 0;
  let cached = 0;
  let reasoning = 0;
  let total = 0;
  let method = `${resolvedProvider}.chat.usage`;

  if ('input_tokens' in usage || 'output_tokens' in usage) {
    inp = safeInt(usage.input_tokens);
    out = safeInt(usage.output_tokens);
    cached = safeInt(usage.input_tokens_details?.cached_tokens);
    reasoning = safeInt(usage.output_tokens_details?.reasoning_tokens);
    total = safeInt(usage.total_tokens, inp + out);
    method = `${resolvedProvider}.responses.usage`;
  } else {
    inp = safeInt(usage.prompt_tokens);
    out = safeInt(usage.completion_tokens);
    cached = safeInt(usage.prompt_tokens_details?.cached_tokens ?? usage.prompt_cache_hit_tokens);
    reasoning = safeInt(usage.completion_tokens_details?.reasoning_tokens);
    total = safeInt(usage.total_tokens, inp + out);
    method = `${resolvedProvider}.chat.usage`;
  }

  return buildReport({
    mode: 'postflight',
    provider: resolvedProvider,
    model: resolvedModel,
    tier: 'tier0_usage',
    authoritative: true,
    confidence: 'exact',
    inputTokens: inp,
    outputTokens: out,
    cachedInputTokens: cached,
    reasoningTokens: reasoning,
    totalTokens: total,
    method,
    metadata: { currency_basis: 'billing_usage' },
    ...costOpts
  });
}

// ---------------------------------------------------------------------------
// Tier 1: Official Pre-flight Token Counting APIs (Web Fetch)
// ---------------------------------------------------------------------------

export function buildTier1Request(
  provider,
  model,
  payload,
  apiKey,
  baseUrl = null,
  matrix = defaultProviderMatrix
) {
  const cfg = matrix?.providers?.[provider] || {};
  const resolvedBase = String(baseUrl || cfg.default_base_url || '').replace(/\/+$/, '');

  if (provider === 'openai') {
    const body = { model };
    if (payload.system) body.instructions = payload.system;
    body.input = payload.messages ? payload.messages : String(payload.text || '');
    if (payload.tools) body.tools = payload.tools;
    return {
      url: `${resolvedBase}/v1/responses/input_tokens`,
      headers: { Authorization: `Bearer ${apiKey}`, 'Content-Type': 'application/json' },
      body
    };
  }

  if (provider === 'anthropic') {
    const messages = payload.messages || [{ role: 'user', content: String(payload.text || '') }];
    const body = { model, messages };
    if (payload.system) body.system = payload.system;
    if (payload.tools) body.tools = payload.tools;
    return {
      url: `${resolvedBase}/v1/messages/count_tokens`,
      headers: {
        'x-api-key': apiKey,
        'anthropic-version': cfg.anthropic_version || '2023-06-01',
        'content-type': 'application/json'
      },
      body
    };
  }

  if (provider === 'google') {
    const url = `${resolvedBase}/v1beta/models/${encodeURIComponent(model)}:countTokens?key=${encodeURIComponent(apiKey)}`;
    const contents = (payload.messages || []).map(msg => ({
      role: msg?.role === 'assistant' ? 'model' : 'user',
      parts: [{ text: extractTextFromContent(msg?.content).text }]
    }));
    if (!contents.length) {
      contents.push({ role: 'user', parts: [{ text: String(payload.text || '') }] });
    }
    let body;
    if (payload.system || payload.tools) {
      const genReq = { model: `models/${model}`, contents };
      if (payload.system) {
        genReq.systemInstruction = { parts: [{ text: extractTextFromContent(payload.system).text }] };
      }
      if (payload.tools) genReq.tools = payload.tools;
      body = { generateContentRequest: genReq };
    } else {
      body = { contents };
    }
    return { url, headers: { 'Content-Type': 'application/json' }, body };
  }

  if (provider === 'xai') {
    return {
      url: `${resolvedBase}/v1/tokenize-text`,
      headers: { Authorization: `Bearer ${apiKey}`, 'Content-Type': 'application/json' },
      body: { model, text: flattenPayloadText(payload).text }
    };
  }

  if (provider === 'cohere') {
    return {
      url: `${resolvedBase}/v1/tokenize`,
      headers: { Authorization: `Bearer ${apiKey}`, 'Content-Type': 'application/json' },
      body: { model, text: flattenPayloadText(payload).text }
    };
  }

  if (provider === 'vllm') {
    const headers = { 'Content-Type': 'application/json' };
    if (apiKey) headers.Authorization = `Bearer ${apiKey}`;
    const body = payload.messages
      ? { model, messages: payload.messages }
      : { model, prompt: flattenPayloadText(payload).text };
    return { url: `${resolvedBase}/tokenize`, headers, body };
  }

  throw new Error(`Provider '${provider}' does not support REST Tier 1 endpoint.`);
}

export function parseTier1Response(provider, data = {}) {
  if (provider === 'openai') return { inputTokens: safeInt(data.input_tokens), method: 'openai.responses.input_tokens' };
  if (provider === 'anthropic') return { inputTokens: safeInt(data.input_tokens), method: 'anthropic.messages.count_tokens' };
  if (provider === 'google') return { inputTokens: safeInt(data.totalTokens), method: 'google.models.countTokens' };
  if (provider === 'xai') return { inputTokens: (data.token_ids || []).length, method: 'xai.tokenize-text' };
  if (provider === 'cohere') return { inputTokens: (data.tokens || []).length, method: 'cohere.tokenize' };
  if (provider === 'vllm') {
    return {
      inputTokens: 'count' in data ? safeInt(data.count) : (data.tokens || []).length,
      method: 'vllm.tokenize'
    };
  }
  throw new Error(`Unsupported Tier 1 response parser for provider '${provider}'.`);
}

export async function countTier1Api(
  provider,
  model,
  payload,
  {
    apiKey = '',
    baseUrl = null,
    timeoutMs = 15000,
    fetchImpl = globalThis.fetch,
    matrix = defaultProviderMatrix,
    pricingTable = defaultPricingTable,
    usdToTwd = null
  } = {}
) {
  const cfg = matrix?.providers?.[provider];
  if (!cfg || !cfg.tier1_endpoint) {
    throw new Error(`Provider '${provider}' has no Tier 1 endpoint configured.`);
  }
  if (!apiKey && provider !== 'vllm') {
    throw new Error(`Missing API key for provider '${provider}' Tier 1 endpoint.`);
  }
  const { url, headers, body } = buildTier1Request(provider, model, payload, apiKey, baseUrl, matrix);
  const res = await fetchImpl(url, {
    method: 'POST',
    headers,
    body: JSON.stringify(body),
    signal: typeof AbortSignal !== 'undefined' && AbortSignal.timeout ? AbortSignal.timeout(timeoutMs) : undefined
  });
  if (!res.ok) {
    const errText = await res.text().catch(() => '');
    throw new Error(`Tier 1 HTTP ${res.status}: ${errText.slice(0, 300)}`);
  }
  const data = await res.json();
  const { inputTokens, method } = parseTier1Response(provider, data);
  const warnings = [];
  if (!cfg.supports_tools_tier1 && payload.tools) {
    warnings.push(`${provider} Tier 1 endpoint only tokenizes text; tool schema overhead may vary.`);
  }
  return buildReport({
    mode: 'preflight',
    provider,
    model,
    tier: 'tier1_api',
    authoritative: true,
    confidence: 'exact',
    inputTokens,
    method,
    warnings,
    metadata: { currency_basis: 'official_preflight' },
    usdToTwd,
    pricingTable
  });
}

// ---------------------------------------------------------------------------
// Tier 3: Calibrated CJK / Latin / Code Heuristic & TTS Stream Estimation
// ---------------------------------------------------------------------------

export function countTier3Heuristic(
  provider,
  model,
  payload,
  {
    fallbackReasons = [],
    matrix = defaultProviderMatrix,
    pricingTable = defaultPricingTable,
    usdToTwd = null
  } = {}
) {
  const cfg = matrix?.providers?.[provider] || matrix?.providers?.generic || { default_cjk_tokens_per_char: 1.4 };
  const cjkRate = Number(cfg.default_cjk_tokens_per_char || 1.4);
  const { text: flatText, hasMultimodal, messageCount } = flattenPayloadText(payload);

  let cjkChars = 0;
  let codePunctChars = 0;
  let otherChars = 0;
  for (const ch of flatText) {
    if (isCjkChar(ch)) cjkChars += 1;
    else if (CODE_PUNCTUATION.has(ch)) codePunctChars += 1;
    else otherChars += 1;
  }

  const textEstimate = cjkChars * cjkRate + otherChars * 0.25 + codePunctChars * 0.35;
  const overhead = messageCount * 4 + (payload?.system ? 4 : 0);
  const estimatedTokens = Math.ceil(textEstimate + overhead);

  const warnings = [
    ...fallbackReasons,
    'Result is a Tier 3 heuristic estimate (not authoritative). Do not use for billing.'
  ];
  if (hasMultimodal) {
    warnings.push('Multimodal content (images/files) detected and excluded from text heuristic; use Tier 1 API.');
  }

  return buildReport({
    mode: 'preflight',
    provider,
    model,
    tier: 'tier3_heuristic',
    authoritative: false,
    confidence: 'estimated',
    inputTokens: estimatedTokens,
    method: 'heuristic.cjk_latin_code_v1',
    warnings,
    metadata: {
      currency_basis: 'heuristic_cjk_latin',
      cjk_chars: cjkChars,
      code_punct_chars: codePunctChars,
      other_chars: otherChars,
      cjk_rate: cjkRate,
      message_overhead: overhead
    },
    usdToTwd,
    pricingTable
  });
}

export function estimateTtsUsage(
  text = '',
  {
    speed = 1.0,
    model = 'gpt-4o-mini-tts',
    provider = 'openai',
    usdToTwd = null,
    pricingTable = defaultPricingTable
  } = {}
) {
  const clean = String(text || '').trim();
  let cjk = 0;
  for (const ch of clean) {
    if (isCjkChar(ch)) cjk += 1;
  }
  const other = Math.max(0, clean.length - cjk);
  const inputTokens = Math.max(1, Math.floor(cjk * 1.25 + other * 0.35 + 0.5));
  const effSpeed = Number.isFinite(Number(speed)) && Number(speed) > 0 ? Number(speed) : 1.0;
  const estSeconds = Math.max(1.0, (cjk / 3.8 + other / 14.0) / effSpeed);
  const outputTokens = Math.max(25, Math.floor(estSeconds * 25.0 + 0.5));

  return buildReport({
    mode: 'postflight',
    provider,
    model,
    tier: 'tier3_heuristic',
    authoritative: false,
    confidence: 'estimated',
    inputTokens,
    outputTokens,
    totalTokens: inputTokens + outputTokens,
    method: 'heuristic.tts_audio_stream_v1',
    warnings: [
      'TTS audio stream endpoint does not return token usage JSON; tokens and cost are estimated from text length and speed.'
    ],
    metadata: { currency_basis: 'heuristic_tts', cjk_chars: cjk, other_chars: other, speed: effSpeed },
    usdToTwd,
    pricingTable
  });
}

export async function countTokens({
  provider,
  model,
  text = null,
  payload = null,
  mode = 'auto',
  apiKey = '',
  baseUrl = null,
  timeoutMs = 15000,
  fetchImpl = globalThis.fetch,
  matrix = defaultProviderMatrix,
  pricingTable = defaultPricingTable,
  usdToTwd = null
} = {}) {
  const prov = String(provider || 'generic').toLowerCase();
  const normPayload = normalizePayload({ text, payload });
  const reasons = [];

  if (mode === 'strict-api') {
    return await countTier1Api(prov, model, normPayload, {
      apiKey,
      baseUrl,
      timeoutMs,
      fetchImpl,
      matrix,
      pricingTable,
      usdToTwd
    });
  }

  if (mode === 'auto') {
    try {
      return await countTier1Api(prov, model, normPayload, {
        apiKey,
        baseUrl,
        timeoutMs,
        fetchImpl,
        matrix,
        pricingTable,
        usdToTwd
      });
    } catch (err) {
      reasons.push(`Tier 1 skipped/failed: ${err?.message || err}`);
    }
  }

  return countTier3Heuristic(prov, model, normPayload, {
    fallbackReasons: reasons,
    matrix,
    pricingTable,
    usdToTwd
  });
}
