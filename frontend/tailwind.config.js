module.exports = {
  // Always controlled explicitly by class, NEVER auto-flipped by Chrome/OS prefers-color-scheme
  darkMode: 'class',
  content: [
    './index.html',
    './src/**/*.{js,jsx,ts,tsx}'
  ],
  theme: {
    extend: {
      colors: {
        // Primary brand color (sellGym navy) + accent tokens
        primary: '#0B2F70',
        brand: {
          navy: '#062056',
          deep: '#06183D',
          lime: '#84F500',
        },
      },
      fontFamily: {
        sans: ['Figtree', 'ui-sans-serif', 'system-ui', '-apple-system', 'BlinkMacSystemFont',
          '"Segoe UI"', 'Roboto', '"Helvetica Neue"', 'Arial', '"Noto Sans"', 'sans-serif'],
      },
    },
  },
  plugins: [
    require('@tailwindcss/forms'), // better base styling for form controls
  ]
};