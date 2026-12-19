import type { Config } from "tailwindcss";

const config: Config = {
  content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        ink: {
          950: "#050507",
          900: "#0a0a0d",
          850: "#0e0e13",
          800: "#13131a",
          700: "#1c1c26",
          600: "#2a2a38",
        },
        brand: {
          300: "#7ee7e1",
          400: "#3dd6cf",
          500: "#19bfb7",
          600: "#0e9d97",
        },
        accent: {
          300: "#b7a8ff",
          400: "#9d8cff",
          500: "#826cff",
        },
      },
      fontFamily: {
        sans: ["var(--font-inter)", "ui-sans-serif", "system-ui", "sans-serif"],
        serif: ["var(--font-serif)", "ui-serif", "Georgia", "serif"],
      },
      maxWidth: {
        chat: "52rem",
      },
      boxShadow: {
        glow: "0 0 32px rgba(61, 214, 207, 0.35)",
        "glow-violet": "0 0 32px rgba(155, 140, 255, 0.35)",
        card: "0 20px 60px rgba(0, 0, 0, 0.45)",
        lift: "0 12px 40px rgba(0, 0, 0, 0.5)",
      },
      keyframes: {
        rise: {
          "0%": { opacity: "0", transform: "translateY(6px)" },
          "100%": { opacity: "1", transform: "translateY(0)" },
        },
        marquee: {
          from: { transform: "translateX(0)" },
          to: { transform: "translateX(-50%)" },
        },
        aurora: {
          "0%": { transform: "translate3d(0, 0, 0) scale(1)" },
          "50%": { transform: "translate3d(40px, -24px, 0) scale(1.08)" },
          "100%": { transform: "translate3d(-24px, 16px, 0) scale(1.04)" },
        },
        float: {
          "0%, 100%": { transform: "translateY(0)" },
          "50%": { transform: "translateY(-8px)" },
        },
        shimmer: {
          from: { backgroundPosition: "200% 0" },
          to: { backgroundPosition: "-200% 0" },
        },
        caret: {
          "0%, 100%": { opacity: "1" },
          "50%": { opacity: "0" },
        },
        "typing-dot": {
          "0%, 60%, 100%": { transform: "translateY(0)" },
          "30%": { transform: "translateY(-4px)" },
        },
      },
      animation: {
        rise: "rise 180ms ease-out",
        marquee: "marquee 42s linear infinite",
        aurora: "aurora 14s ease-in-out infinite alternate",
        float: "float 6s ease-in-out infinite",
        shimmer: "shimmer 2.2s linear infinite",
        caret: "caret 1.1s step-end infinite",
        "typing-dot": "typing-dot 1.2s ease-in-out infinite",
      },
    },
  },
  plugins: [],
};

export default config;
