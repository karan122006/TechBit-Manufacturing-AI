/** @type {import('tailwindcss').Config} */
// TechBit design tokens. "slate" is the neutral scale and "blue" the single accent, so every
// existing page picks them up. Neutral 400+ all pass 4.5:1 on white (400 was 2.6:1 before).
export default {
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  theme: {
    extend: {
      colors: {
        slate: {
          50: '#F7F7F8', 100: '#EFEFF2', 200: '#E4E4E9', 300: '#CFCFD6', 400: '#71717C',
          500: '#62626C', 600: '#4D4D56', 700: '#3A3A42', 800: '#26262C', 900: '#17171B', 950: '#0E0E11',
        },
        blue: {
          50: '#EFF3FE', 100: '#DDE6FD', 200: '#C0D0FB', 300: '#94AEF6', 400: '#6188EE', 500: '#3E66E0',
          600: '#2E52CC', 700: '#2641A8', 800: '#223886', 900: '#1F316A',
        },
      },
      fontFamily: {
        sans: ['Inter', 'ui-sans-serif', 'system-ui', '-apple-system', 'Segoe UI', 'Roboto', 'sans-serif'],
      },
      fontSize: {
        // 12px text was common for content; lift the small sizes a touch for all-day reading
        xs: ['0.8125rem', '1.25rem'],
        sm: ['0.875rem', '1.375rem'],
      },
      borderRadius: { lg: '0.625rem', xl: '0.875rem' },
      boxShadow: { card: '0 1px 2px rgba(16,16,20,0.04)' },
    },
  },
  plugins: [],
}
