import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  build: {
    rolldownOptions: {
      output: {
        codeSplitting: {
          groups: [
            { name: 'react-vendor', test: /node_modules[\\/](react|react-dom|react-router|react-router-dom)[\\/]/, priority: 30 },
            { name: 'antd-vendor', test: /node_modules[\\/](antd|@ant-design[\\/]icons|@ant-design[\\/]cssinjs|@rc-component|rc-)[\\/]/, priority: 20 },
          ],
        },
      },
    },
  },
})
