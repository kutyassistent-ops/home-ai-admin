/** @type {import('tailwindcss').Config} */
module.exports = {
  darkMode: "class",
  content: [
    "./src/**/*.{ts,tsx}",
    // Классы модулей должны попасть в общий CSS на этапе сборки
    // фронтенда, иначе динамически загруженные бандлы останутся без стилей.
    "../backend/modules/*/frontend/src/**/*.{ts,tsx}",
  ],
  theme: {
    extend: {},
  },
  plugins: [],
};