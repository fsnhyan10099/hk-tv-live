// Cloudflare Pages Function: 零缓冲极速流式透传代理（解决大码率直播分片攒内存卡顿问题）
export async function onRequest(context) {
  const { request } = context;

  if (request.method === 'OPTIONS') {
    return new Response(null, {
      status: 204,
      headers: {
        'Access-Control-Allow-Origin': '*',
        'Access-Control-Allow-Methods': 'GET, HEAD, OPTIONS',
        'Access-Control-Allow-Headers': '*'
      }
    });
  }

  const reqUrl = new URL(request.url);
  const target = reqUrl.searchParams.get('url');
  if (!target || !/^https?:\/\//i.test(target)) {
    return new Response('Missing or invalid url parameter', { status: 400 });
  }

  try {
    const targetObj = new URL(target);
    const reqHeaders = new Headers({
      'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36',
      'Accept': '*/*',
      'Referer': targetObj.origin + '/'
    });
    const range = request.headers.get('Range');
    if (range) reqHeaders.set('Range', range);

    let upstream = await fetch(target, { method: 'GET', headers: reqHeaders, redirect: 'follow' });
    if (upstream.status >= 500) {
      upstream = await fetch(target, { method: 'GET', headers: reqHeaders, redirect: 'follow' });
    }

    if (!upstream.ok && upstream.status !== 206) {
      return new Response('Upstream error: ' + upstream.status, {
        status: upstream.status,
        headers: { 'Access-Control-Allow-Origin': '*' }
      });
    }

    if (!upstream.body) {
      return new Response(null, {
        status: upstream.status,
        headers: { 'Access-Control-Allow-Origin': '*' }
      });
    }

    const finalUrl = upstream.url || target;
    const reader = upstream.body.getReader();

    // 仅嗅探首包前 16+ 字节判断是否为 #EXTM3U 播放列表，视频分片绝不整块进内存缓冲
    const headChunks = [];
    let headLen = 0;
    while (headLen < 16) {
      const { done, value } = await reader.read();
      if (done) break;
      if (value && value.byteLength > 0) {
        headChunks.push(value);
        headLen += value.byteLength;
      }
    }

    if (headLen === 0) {
      return new Response(null, {
        status: upstream.status,
        headers: { 'Access-Control-Allow-Origin': '*' }
      });
    }

    const peek = new Uint8Array(Math.min(64, headLen));
    let offset = 0;
    for (const c of headChunks) {
      const slice = c.subarray(0, Math.min(c.byteLength, peek.byteLength - offset));
      peek.set(slice, offset);
      offset += slice.byteLength;
      if (offset >= peek.byteLength) break;
    }

    const headText = new TextDecoder('utf-8').decode(peek).trimStart();
    const isM3u8 = headText.startsWith('#EXTM3U');

    // 分支 1：非 M3U8（即 TS/fMP4 视频分片，包含伪装成 image/jpeg 或无后缀的大分片）-> 零延迟边收边发！
    if (!isM3u8) {
      const passthrough = new ReadableStream({
        start(controller) {
          for (const c of headChunks) controller.enqueue(c);
        },
        async pull(controller) {
          try {
            const { done, value } = await reader.read();
            if (done) controller.close();
            else controller.enqueue(value);
          } catch (e) {
            controller.error(e);
          }
        },
        cancel(reason) {
          reader.cancel(reason).catch(() => {});
        }
      });

      let ct = upstream.headers.get('Content-Type') || 'video/mp2t';
      // 修正部分源站将 MPEG-TS (首字节 0x47) 伪装成 image/jpeg 或 text/plain 的响应头
      if (peek[0] === 0x47 && /^(image|text)\//i.test(ct)) {
        ct = 'video/mp2t';
      }

      const respHeaders = new Headers({
        'Content-Type': ct,
        'Access-Control-Allow-Origin': '*',
        'Cache-Control': 'public, max-age=30'
      });
      const cl = upstream.headers.get('Content-Length');
      if (cl) respHeaders.set('Content-Length', cl);
      const cr = upstream.headers.get('Content-Range');
      if (cr) respHeaders.set('Content-Range', cr);

      return new Response(passthrough, {
        status: upstream.status,
        headers: respHeaders
      });
    }

    // 分支 2：确实是 #EXTM3U 文本列表（通常仅 1~10 KB），读完后改写内部路径
    const allChunks = [...headChunks];
    let totalLen = headLen;
    while (totalLen < 2 * 1024 * 1024) {
      const { done, value } = await reader.read();
      if (done) break;
      if (value && value.byteLength > 0) {
        allChunks.push(value);
        totalLen += value.byteLength;
      }
    }

    const fullBuf = new Uint8Array(totalLen);
    let pos = 0;
    for (const c of allChunks) {
      fullBuf.set(c, pos);
      pos += c.byteLength;
    }

    const text = new TextDecoder('utf-8').decode(fullBuf);
    const rewritten = text.split(/\r?\n/).map(line => {
      const trimmed = line.trim();
      if (!trimmed) return line;
      if (trimmed.startsWith('#')) {
        return line.replace(/URI="([^"]+)"/gi, (_, uri) => {
          try {
            const abs = new URL(uri, finalUrl).href;
            return `URI="/proxy?url=${encodeURIComponent(abs)}"`;
          } catch {
            return `URI="${uri}"`;
          }
        });
      }
      try {
        const abs = new URL(trimmed, finalUrl).href;
        return `/proxy?url=${encodeURIComponent(abs)}`;
      } catch {
        return line;
      }
    }).join('\n');

    return new Response(rewritten, {
      status: 200,
      headers: {
        'Content-Type': 'application/vnd.apple.mpegurl; charset=utf-8',
        'Access-Control-Allow-Origin': '*',
        'Cache-Control': 'no-store, no-cache, must-revalidate'
      }
    });
  } catch (err) {
    return new Response('Proxy fetch failed: ' + err.message, {
      status: 502,
      headers: { 'Access-Control-Allow-Origin': '*' }
    });
  }
}
