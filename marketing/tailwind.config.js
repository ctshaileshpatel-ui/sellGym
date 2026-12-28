export default {
  content: [
    './index.html',
    './guide/**/*.html',
    './privacy/**/*.html',
    './terms/**/*.html',
    './refund-policy/**/*.html',
    './acceptable-use/**/*.html',
    './data-deletion/**/*.html',
    './security/**/*.html',
    './contact/**/*.html',
    './alternatives/**/*.html',
    './features/**/*.html',
    './use-cases/**/*.html',
    './tools/**/*.html',
    './src/**/*.{js,ts}',
  ],
  theme: {
    extend: {
      colors: {
        brand: {
          navy: '#062056',
          deep: '#041438',
          royal: '#0B2F70',
          lime: '#84F500',
          limeDark: '#69C700',
        },
      },
      fontFamily: {
        sans: ['"Plus Jakarta Sans"', 'system-ui', '-apple-system', 'sans-serif'],
      },
      boxShadow: {
        glow: '0 16px 40px -12px rgba(132, 245, 0, 0.35)',
        navy: '0 20px 50px -15px rgba(6, 32, 86, 0.25)',
      },
    },
  },
  plugins: [],
};
