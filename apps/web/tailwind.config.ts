import type { Config } from "tailwindcss";

const config: Config = {
  content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        ink: {
          950: "#06090e",
          900: "#0a0f16",
          850: "#0d131c",
          800: "#111927",
          700: "#1a2435",
          600: "#26344a",
        },
        brand: {
          300: "#7ee7e1",
          400: "#3dd6cf",
          500: "#19bfb7",
          600: "#0e9d97",
        },
        accent: {
          400: "#9d8cff",
          500: "#826cff",
        },
      },
      maxWidth: {
        chat: "52rem",
      },
      keyframes: {
        rise: {
          "0%": { opacity: "0", transform: "translateY(4px)" },
          "100%": { opacity: "1", transform: "translateY(0)" },
        },
      },
      animation: {
        rise: "rise 160ms ease-out",
      },
    },
  },
  plugins: [],
};

export default config;
