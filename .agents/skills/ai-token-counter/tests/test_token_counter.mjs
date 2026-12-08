import test from 'node:test';
import assert from 'node:assert/strict';
import samples from '../examples/postflight_usage_samples.json' with { type: 'json' };
import vectors from '../examples/parity_vectors.json' with { type: 'json' };
import {
  SCHEMA_VERSION,
  normalizeUsage,
  normalizePayload,
  buildTier1Request,
  parseTier1Response,
  countTier3Heuristic,
  estimateTtsUsage,
  countTokens
} from '../scripts/token_counter.mjs';

test('JS core normalizes all 7 postflight provider samples identically to Python', () => {
  const oai = normalizeUsage(samples.openai_responses, { provider: 'auto' });
  assert.equal(oai.schema_version, SCHEMA_VERSION);
  assert.equal(oai.provider, 'openai');
  assert.equal(oai.tier, 'tier0_usage');
  assert.equal(oai.authoritative, true);
  assert.equal(oai.tokens.input_tokens, 1200);
  assert.equal(oai.tokens.output_tokens, 350);
  assert.equal(oai.tokens.cached_input_tokens, 500);
  assert.equal(oai.tokens.reasoning_tokens, 80);
  assert.equal(oai.tokens.total_tokens, 1550);

  const ant = normalizeUsage(samples.anthropic_messages, { provider: 'auto' });
  assert.equal(ant.provider, 'anthropic');
  assert.equal(ant.tokens.total_tokens, 1500);

  const gem = normalizeUsage(samples.google_gemini, { provider: 'auto' });
  assert.equal(gem.provider, 'google');
  assert.equal(gem.tokens.reasoning_tokens, 120);
  assert.equal(gem.tokens.total_tokens, 1270);

  const br = normalizeUsage(samples.aws_bedrock, { provider: 'auto', model: 'anthropic.claude-3-5-sonnet' });
  assert.equal(br.provider, 'bedrock');
  assert.equal(br.tokens.total_tokens, 1230);
  assert.equal(br.cost.matched_model, 'claude-3-5-sonnet');

  const ds = normalizeUsage(samples.deepseek_chat, { provider: 'auto' });
  assert.equal(ds.provider, 'deepseek');
  assert.equal(ds.tokens.cached_input_tokens, 256);

  const co = normalizeUsage(samples.cohere_chat, { provider: 'auto', model: 'command-a' });
  assert.equal(co.provider, 'cohere');
  assert.equal(co.tokens.total_tokens, 640);

  const ol = normalizeUsage(samples.ollama_local, { provider: 'auto' });
  assert.equal(ol.provider, 'ollama');
  assert.equal(ol.tokens.total_tokens, 460);
});

test('JS core passes every cross-language parity vector (postflight cost, Tier 3 heuristic, TTS)', () => {
  for (const c of vectors.postflight_cases) {
    const rep = normalizeUsage(c.raw, {
      provider: c.provider,
      model: c.model,
      imageCount: c.image_count || 0
    });
    const exp = c.expected;
    assert.equal(rep.provider, exp.provider, c.name);
    assert.equal(rep.cost.matched_model, exp.matched_model, c.name);
    assert.equal(rep.tokens.input_tokens, exp.input_tokens, c.name);
    assert.equal(rep.tokens.cached_input_tokens, exp.cached_input_tokens, c.name);
    assert.equal(rep.tokens.output_tokens, exp.output_tokens, c.name);
    assert.equal(rep.tokens.total_tokens, exp.total_tokens, c.name);
    if ('cache_creation_tokens' in exp) {
      assert.equal(rep.tokens.cache_creation_tokens, exp.cache_creation_tokens, c.name);
    }
    if ('reasoning_tokens' in exp) {
      assert.equal(rep.tokens.reasoning_tokens, exp.reasoning_tokens, c.name);
    }
    assert.equal(rep.cost.estimated_usd, exp.estimated_usd, c.name);
    assert.equal(rep.cost.estimated_twd, exp.estimated_twd, c.name);
  }

  for (const c of vectors.heuristic_cases) {
    const payload = normalizePayload({ text: c.text });
    const rep = countTier3Heuristic(c.provider, c.model, payload);
    assert.equal(rep.tokens.input_tokens, c.expected_input_tokens, c.name);
    assert.equal(rep.authoritative, false, c.name);
  }

  for (const c of vectors.tts_cases) {
    const rep = estimateTtsUsage(c.text, { speed: c.speed, model: c.model });
    assert.equal(rep.tokens.input_tokens, c.expected_input_tokens, c.name);
    assert.equal(rep.tokens.output_tokens, c.expected_output_tokens, c.name);
    assert.equal(rep.authoritative, false, c.name);
    assert.equal(rep.cost.priced, true, c.name);
  }
});

test('JS core Tier 1 request builders, response parsers, and offline/strict-api orchestration work cleanly', async () => {
  const payload = {
    system: 'You are a concise assistant.',
    messages: [{ role: 'user', content: 'Hello world' }],
    tools: [{ name: 'ping' }]
  };
  const oaiReq = buildTier1Request('openai', 'gpt-4o', payload, 'sk-test');
  assert.equal(oaiReq.url, 'https://api.openai.com/v1/responses/input_tokens');
  assert.equal(oaiReq.headers.Authorization, 'Bearer sk-test');
  assert.deepEqual(parseTier1Response('openai', { input_tokens: 42 }), { inputTokens: 42, method: 'openai.responses.input_tokens' });

  const gemReq = buildTier1Request('google', 'gemini-2.5-flash', payload, 'gem-key');
  assert.match(gemReq.url, /\/v1beta\/models\/gemini-2\.5-flash:countTokens\?key=gem-key/);
  assert.deepEqual(parseTier1Response('google', { totalTokens: 99 }), { inputTokens: 99, method: 'google.models.countTokens' });

  await assert.rejects(() => countTokens({ provider: 'anthropic', model: 'claude-3-5-sonnet', text: 'hi', mode: 'strict-api' }), /Missing API key/);

  const offline = await countTokens({ provider: 'openai', model: 'gpt-4.1-mini', text: '測試文字', mode: 'offline' });
  assert.equal(offline.tier, 'tier3_heuristic');
  assert.equal(offline.cost.priced, true);
});
