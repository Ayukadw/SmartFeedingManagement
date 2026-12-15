import { Component, Suspense, lazy } from 'react';
import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import { ConfigProvider, Button, Card, Typography } from 'antd';
import LandingPage from './pages/LandingPage';
import { isAuthenticated } from './api';
import { ConfirmModalHost, LoadingState } from './components/SystemStates';

// Code splitting berbasis rute: panel admin & pustaka grafik berat hanya diunduh saat dibutuhkan
const MainLayout = lazy(() => import('./layouts/MainLayout'));
const Dashboard = lazy(() => import('./pages/Dashboard'));
const FeedingLog = lazy(() => import('./pages/FeedingLog'));
const Analysis = lazy(() => import('./pages/Analysis'));
const Settings = lazy(() => import('./pages/Settings'));

// Deep Marine Blue Design Tokens (#DCEAF7, #4A74A7, #142A44, #081426) untuk Ant Design ConfigProvider
const enterpriseTheme = {
  token: {
    colorPrimary: '#4a74a7',
    colorPrimaryHover: '#385c8a',
    colorPrimaryActive: '#142a44',
    colorPrimaryBg: '#edf4fa',
    colorPrimaryBgHover: '#dceaf7',
    colorPrimaryBorder: '#b8d3ee',
    colorPrimaryBorderHover: '#8fb5dc',
    colorInfo: '#4a74a7',
    colorSuccess: '#059669',
    colorWarning: '#d97706',
    colorError: '#dc2626',
    colorTextBase: '#081426',
    colorBgLayout: '#f4f8fb',
    colorBgContainer: '#ffffff',
    colorBorder: '#d5e2ee',
    colorBorderSecondary: '#edf4fa',
    borderRadius: 8,
    fontFamily: "-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif",
    fontSize: 14,
    wireframe: false,
  },
  components: {
    Card: {
      headerBg: '#ffffff',
      headerFontSize: 14,
      paddingLG: 24,
    },
    Table: {
      headerBg: '#edf4fa',
      headerColor: '#142a44',
      rowHoverBg: '#f2f7fc',
      borderColor: '#d5e2ee',
    },
    Menu: {
      itemSelectedBg: '#dceaf7',
      itemSelectedColor: '#142a44',
      itemHoverBg: '#edf4fa',
      itemHoverColor: '#142a44',
    },
    Button: {
      controlHeight: 36,
      controlHeightLG: 42,
      fontWeight: 500,
    },
  },
};

// Error Boundary agar jika ada kendala render pada komponen anak tidak pernah menghasilkan layar putih kosong
class RouteErrorBoundary extends Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false, errorMessage: '' };
  }

  static getDerivedStateFromError(error) {
    return { hasError: true, errorMessage: error?.message || 'Terjadi kesalahan saat memuat tampilan.' };
  }

  render() {
    if (this.state.hasError) {
      return (
        <div style={{ padding: 24, maxWidth: 640, margin: '40px auto' }}>
          <Card>
            <Typography.Title level={5} style={{ marginTop: 0, color: '#081426' }}>
              Gagal Memuat Komponen Halaman
            </Typography.Title>
            <Typography.Paragraph type="secondary" style={{ fontSize: 13 }}>
              {this.state.errorMessage}
            </Typography.Paragraph>
            <Button
              type="primary"
              onClick={() => {
                this.setState({ hasError: false, errorMessage: '' });
                window.location.reload();
              }}
            >
              Muat Ulang Halaman
            </Button>
          </Card>
        </div>
      );
    }
    return this.props.children;
  }
}

// Route Guard: Melindungi seluruh rute admin panel
const ProtectedRoute = ({ children }) => {
  if (!isAuthenticated()) {
    return <Navigate to="/" state={{ openLoginModal: true }} replace />;
  }
  return children;
};

const RouteFallback = () => (
  <div style={{ padding: 24, maxWidth: 1200, margin: '0 auto' }}>
    <LoadingState tip="Memuat halaman..." />
  </div>
);

function App() {
  return (
    <ConfigProvider theme={enterpriseTheme}>
      <BrowserRouter>
        <ConfirmModalHost />
        <RouteErrorBoundary>
          <Suspense fallback={<RouteFallback />}>
            <Routes>
              {/* Halaman Ringkasan Penelitian Publik */}
              <Route path="/" element={<LandingPage />} />

              {/* Panel Admin Terintegrasi */}
              <Route
                element={
                  <ProtectedRoute>
                    <MainLayout />
                  </ProtectedRoute>
                }
              >
                <Route path="dashboard" element={<Dashboard />} />
                <Route path="feeding-log" element={<FeedingLog />} />
                <Route path="analysis" element={<Analysis />} />
                <Route path="settings" element={<Settings />} />
              </Route>

              {/* Fallback ke Halaman Publik */}
              <Route path="*" element={<Navigate to="/" replace />} />
            </Routes>
          </Suspense>
        </RouteErrorBoundary>
      </BrowserRouter>
    </ConfigProvider>
  );
}

export default App;
