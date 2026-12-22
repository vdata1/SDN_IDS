
const http2 = require('node:http2');

const server = http2.createServer({
    maxSessionMemory: 1
});

console.log('[CONFIG] Node.js:', process.version);
console.log('[CONFIG] HTTP/2 maxSessionMemory: 1 MB');

server.on('request', (req, res) => {
    console.log('[SERVER] Incoming request:', req.url);

    // Intentionally do not consume req.
    // This models an application that leaves request bodies unread.

    setTimeout(() => {
        if (!res.destroyed) {
            res.end('Request completed');
        }
    }, 15000);
    const mem = process.memoryUsage();

    console.log('[MEMORY]', {
        rss: (mem.rss / 1024 / 1024).toFixed(2) + ' MB',
        heapUsed: (mem.heapUsed / 1024 / 1024).toFixed(2) + ' MB',
        external: (mem.external / 1024 / 1024).toFixed(2) + ' MB',
        arrayBuffers: (mem.arrayBuffers / 1024 / 1024).toFixed(2) + ' MB'
    });	
});
/*
setInterval(() => {
    const mem = process.memoryUsage();

    console.log('[MEMORY]', {
        rss: (mem.rss / 1024 / 1024).toFixed(2) + ' MB',
        heapUsed: (mem.heapUsed / 1024 / 1024).toFixed(2) + ' MB',
        external: (mem.external / 1024 / 1024).toFixed(2) + ' MB',
        arrayBuffers: (mem.arrayBuffers / 1024 / 1024).toFixed(2) + ' MB'
    });
}, 1000);
*/
server.on('stream', (stream, headers) => {
    console.log('[STREAM]', {
        id: stream.id,
        method: headers[':method'],
        path: headers[':path'],
        readable: stream.readable
    });

    // Deliberately do not consume incoming DATA.
});

server.on('session', (session) => {
    console.log('[SERVER] New HTTP/2 session');

    setInterval(() => {
        if (!session.destroyed) {
            const mem = process.memoryUsage();

            console.log(
                `[MEMORY] RSS: ${(mem.rss / 1024 / 1024).toFixed(2)} MB`
            );
        }
    }, 1000).unref();
});

server.listen(8443, '127.0.0.1', () => {
    console.log('[SERVER] Listening on 127.0.0.1:8443');
});

