// Cloudflare Pages Function: 将 HTTP / 无跨域头的直播源转为同源 HTTPS 流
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
    const reqHeaders = new Headers({
      'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36',
      'Accept': '*/*'
    });
    const range = request.headers.get('Range');
    if (range) reqHeaders.set('Range', range);

    const upstream = await fetch(target, {
      method: 'GET',
      headers: reqHeaders,
      redirect: 'follow'
    });

    if (!upstream.ok && upstream.status !== 206) {
      return new Response('Upstream error: ' + upstream.status, {
        status: upstream.status,
        headers: { 'Access-Control-Allow-Origin': '*' }
      });
    }

    const finalUrl = upstream.url || target;
    const pathname = new URL(finalUrl).pathname.toLowerCase();
    const ct = (upstream.headers.get('Content-Type') || '').toLowerCase();

    const isM3u8Hint = pathname.endsWith('.m3u8') || pathname.endsWith('.m3u') || ct.includes('mpegurl');
    const isBinarySegment = !isM3u8Hint && (/\.(ts|m4s|mp4|aac|mp3|flv|key)$/i.test(pathname) || ct.startsWith('video/'));

    if (!isBinarySegment) {
      const buf = await upstream.arrayBuffer();
      const text = new TextDecoder('utf-8').decode(buf);

      // 若是 M3U8 列表，自动改写内部子流和 .ts 分片走同源代理
      if (text.trimStart().startsWith('#EXTM3U')) {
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
      }

      return new Response(buf, {
        status: upstream.status,
        headers: {
          'Content-Type': upstream.headers.get('Content-Type') || 'application/octet-stream',
          'Access-Control-Allow-Origin': '*'
        }
      });
    }

    // 视频分片直接流式透传
    const respHeaders = new Headers();
    respHeaders.set('Content-Type', upstream.headers.get('Content-Type') || 'video/mp2t');
    respHeaders.set('Access-Control-Allow-Origin', '*');
    const contentLength = upstream.headers.get('Content-Length');
    if (contentLength) respHeaders.set('Content-Length', contentLength);
    const contentRange = upstream.headers.get('Content-Range');
    if (contentRange) respHeaders.set('Content-Range', contentRange);

    return new Response(upstream.body, {
      status: upstream.status,
      headers: respHeaders
    });
  } catch (err) {
    return new Response('Proxy fetch failed: ' + err.message, {
      status: 502,
      headers: { 'Access-Control-Allow-Origin': '*' }
    });
  }
}
