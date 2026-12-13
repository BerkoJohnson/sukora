/** @type {import('tailwindcss').Config} */
module.exports = {
  darkMode: 'class',
  content: [
    './templates/**/*.html',
    './**/templates/**/*.html',
    './static/**/*.js',
  ],
  theme: {
    extend: {
      colors: {
        brand: {
          50: '#f0f7ff',
          100: '#e0effe',
          200: '#bae6fd',
          300: '#7dd3fc',
          400: '#38bdf8',
          500: '#0284c7', // Primary Blue
          600: '#0369a1',
          700: '#075985',
          800: '#0a527a',
          900: '#0c4a6e',
          950: '#082f49',
        },
        house: {
          house1: '#ef4444', // Red House
          house2: '#3b82f6', // Blue House
          house3: '#eab308', // Yellow House
          house4: '#22c55e', // Green House
        }
      },
      fontSize: {
        '2xs': ['0.65rem', { lineHeight: '0.85rem' }],
        'xs': ['0.75rem', { lineHeight: '1rem' }],
        'sm': ['0.8125rem', { lineHeight: '1.125rem' }],
        'base': ['0.875rem', { lineHeight: '1.25rem' }],
      },
      spacing: {
        '0.2': '0.05rem',
      },
      boxShadow: {
        '2xs': '0 1px 0 0 rgb(0 0 0 / 0.05)',
        xs: '0 1px 2px 0 rgb(0 0 0 / 0.05)',
      },
      minWidth: {
        '52': '13rem',
      },
      scale: {
        '98': '.98',
      },
      backdropBlur: {
        xs: '4px',
      },
    },
  },
  plugins: [],
}