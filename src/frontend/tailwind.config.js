import animate from 'tailwindcss-animate'

/** @type {import('tailwindcss').Config} */
// Eunomic design tokens, taken from the logo palette (navy #0C2340, green #1C8064, mint #74D1B3,
// pale #F2F7F6). "slate" is the neutral scale tinted toward the brand navy and "blue" is the single
// accent (the brand green), so every existing page picks them up without class changes.
// Contrast: slate-400 and darker pass 4.5:1 on white and on the pale background; green-600 passes
// on white (4.86:1) but is 4.49:1 on pale, so small accent text on pale uses blue-700.
export default {
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  theme: {
    extend: {
      colors: {
        slate: {
          50: '#F7F8FA', 100: '#EEF1F3', 200: '#E2E6EB', 300: '#CCD3DB', 400: '#60738A',
          500: '#526175', 600: '#414D5D', 700: '#323C48', 800: '#212830', 900: '#0C2340', 950: '#07152A',
        },
        blue: {
          50: '#EFFAF7', 100: '#DBF5EE', 200: '#B8EADC', 300: '#88DDC5', 400: '#4DCBA8', 500: '#2E9E7F',
          600: '#1C8064', 700: '#1D634F', 800: '#174F3F', 900: '#113B30',
        },
        // shadcn/ui tokens; values in src/index.css
        border: 'hsl(var(--border))', input: 'hsl(var(--input))', ring: 'hsl(var(--ring))',
        background: 'hsl(var(--background))', foreground: 'hsl(var(--foreground))',
        ...Object.fromEntries(['primary', 'secondary', 'destructive', 'success', 'muted', 'accent', 'popover', 'card'].map((c) => [c, {
          DEFAULT: `hsl(var(--${c}) / <alpha-value>)`, foreground: `hsl(var(--${c}-foreground) / <alpha-value>)`,
        }])),
        brand: { navy: '#0C2340', green: '#1C8064', mint: '#74D1B3', pale: '#F2F7F6' },
      },
      fontFamily: {
        sans: ['Inter', 'ui-sans-serif', 'system-ui', '-apple-system', 'Segoe UI', 'Roboto', 'sans-serif'],
        display: ['Figtree', 'Inter', 'ui-sans-serif', 'system-ui', 'sans-serif'],
      },
      fontSize: {
        // 12px text was common for content; lift the small sizes a touch for all-day reading
        xs: ['0.8125rem', '1.25rem'],
        sm: ['0.875rem', '1.375rem'],
      },
      borderRadius: { md: '0.25rem', lg: '0.375rem', xl: '0.5rem' },
      boxShadow: { card: 'none' },
    },
  },
  plugins: [animate],
}
