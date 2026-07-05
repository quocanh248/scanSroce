/** @type {import('tailwindcss').Config} */
module.exports = {
  content: [
    "./templates/**/*.html",
    "./**/templates/**/*.html",
    "./**/static/**/*.js",
    "./**/*.py",
  ],

  safelist: [
    // Toàn bộ màu nền, màu chữ và màu viền thông dụng
    {
      pattern:
        /^(bg|text|border)-(slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose)-(50|100|200|300|400|500|600|700|800|900|950)$/,
      variants: [
        "hover",
        "focus",
        "active",
        "disabled",
      ],
    },

    // Một số class nền/chữ không có cấp độ màu
    "bg-white",
    "bg-black",
    "bg-transparent",
    "text-white",
    "text-black",
    "text-transparent",
    "border-white",
    "border-black",
    "border-transparent",
  ],

  theme: {
    extend: {},
  },

  plugins: [],
};