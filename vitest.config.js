export default {
  test: {
    globals: true,
    environment: 'jsdom',
    include: ['frontend/src/**/*.test.{ts,tsx}'],
    // jsdom の生成だけで所要時間の84%（26ファイルぶん・45.9秒）を占めていた。
    // vmThreads はファイルごとの分離を保ったまま jsdom をワーカーで使い回す。
    // isolate:false は lib/core.js の state singleton がファイル間で漏れるので使わない。
    pool: 'vmThreads',
  },
  esbuild: { jsx: 'automatic', jsxImportSource: 'preact' },
};
