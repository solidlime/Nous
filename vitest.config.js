export default {
  test: {
    globals: true,
    environment: 'jsdom',
    include: ['nous/api/http/static-next/**/*.test.js', 'extensions/**/*.test.ts'],
  },
};
