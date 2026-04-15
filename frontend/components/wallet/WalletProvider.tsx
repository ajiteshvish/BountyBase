'use client';

import React, { createContext, useContext, useEffect, useState, useCallback, ReactNode } from 'react';
import toast from 'react-hot-toast';

interface WalletContextType {
  address: string | null;
  authToken: string | null;
  connectWallet: () => Promise<void>;
  disconnectWallet: () => void;
  getAuthHeaders: () => Record<string, string>;
}

const WalletContext = createContext<WalletContextType | undefined>(undefined);

// Define type for error locally if not exported from package
interface PeraWalletError extends Error {
  data?: {
    type?: string;
  };
}

interface PeraWalletConnector {
  disconnect: () => Promise<void>;
  reconnectSession: () => Promise<string[]>;
  connect: () => Promise<string[]>;
  signData: (data: { data: Uint8Array; message: string }[], address: string) => Promise<Uint8Array[]>;
  signTransaction: (
    txGroups: { txn: unknown; signers?: string[]; message?: string }[][]
  ) => Promise<Uint8Array[]>;
  connector?: {
    on?: (event: string, handler: () => void) => void;
  };
}

const WALLET_STORAGE_KEYS = ['walletconnect', 'PeraWallet.Wallet'];

const clearWalletSessionStorage = () => {
  if (typeof window === 'undefined') {
    return;
  }

  for (const key of WALLET_STORAGE_KEYS) {
    window.localStorage.removeItem(key);
    window.sessionStorage.removeItem(key);
  }
};

// Global instance to handle singleton pattern on client side
export let peraWallet: PeraWalletConnector;

let peraWalletLoader: Promise<PeraWalletConnector> | null = null;

const loadPeraWallet = async (): Promise<PeraWalletConnector> => {
  if (peraWallet) {
    return peraWallet;
  }

  if (!peraWalletLoader) {
    peraWalletLoader = import('@perawallet/connect').then(({ PeraWalletConnect }) => {
      peraWallet = new PeraWalletConnect({
        shouldShowSignTxnToast: true,
      }) as PeraWalletConnector;
      return peraWallet;
    });
  }

  return peraWalletLoader;
};

export const WalletProvider = ({ children }: { children: ReactNode }) => {
  const [address, setAddress] = useState<string | null>(null);
  const [authToken, setAuthToken] = useState<string | null>(null);

  const resetWalletSession = useCallback(async () => {
    try {
      const wallet = peraWallet;
      if (wallet) {
        await wallet.disconnect();
      }
    } catch (error) {
      console.warn('Wallet disconnect cleanup failed:', error);
    } finally {
      clearWalletSessionStorage();
      setAddress(null);
      setAuthToken(null);
    }
  }, []);

  // Authenticate with the backend after wallet connect
  const authenticate = useCallback(async (walletAddress: string, toastId?: string) => {
    try {
      const wallet = await loadPeraWallet();
      // 1. Get challenge nonce from backend
      const challengeRes = await fetch(`/api/auth/challenge?address=${walletAddress}`);
      if (!challengeRes.ok) throw new Error(`Challenge request failed: ${challengeRes.status}`);
      const challengeData = await challengeRes.json();
      if (!challengeData.success) throw new Error('Failed to get challenge');
      
      const nonce = challengeData.nonce;

      // 2. Sign the nonce using Pera Wallet
      const encoder = new TextEncoder();
      const dataToSign = encoder.encode(nonce);

      if (toastId) toast.loading('Please confirm signature in Pera Wallet...', { id: toastId });

      const signedData = await wallet.signData(
        [{ data: dataToSign, message: 'Sign to authenticate with BountyBase' }],
        walletAddress
      );

      // 3. Convert signature to base64
      const signatureBytes = signedData[0];
      const signatureB64 = btoa(String.fromCharCode(...signatureBytes));

      // 4. Verify signature with backend and get JWT
      const verifyRes = await fetch('/api/auth/verify', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          address: walletAddress,
          nonce,
          signature: signatureB64,
        }),
      });

      if (!verifyRes.ok) throw new Error(`Verify request failed: ${verifyRes.status}`);
      const verifyData = await verifyRes.json();
      if (!verifyData.success) throw new Error('Authentication failed');

      setAuthToken(verifyData.token);
      if (toastId) toast.success('Wallet authenticated successfully!', { id: toastId });
      console.log('Wallet authenticated successfully');
    } catch (err: any) {
      console.warn('Authentication skipped (backend may be offline):', err?.message);
      setAuthToken(null);
      if (toastId) {
        toast.error(
          'Wallet connected, but backend auth failed. Protected actions will stay locked until this is fixed.',
          { id: toastId }
        );
      }
      // Still allow wallet connection even if auth fails
      // User can retry auth by disconnecting and reconnecting
    }
  }, []);

  useEffect(() => {
    let disposed = false;

    void loadPeraWallet()
      .then((wallet) => wallet.reconnectSession().then((accounts) => ({ wallet, accounts })))
      .then(({ wallet, accounts }) => {
        if (disposed) {
          return;
        }

        wallet.connector?.on?.('disconnect', disconnectWallet);

        if (accounts.length) {
          setAddress(accounts[0]);
          authenticate(accounts[0]);
        }
      })
      .catch(async (error) => {
        console.warn('Unable to restore Pera session, clearing stale WalletConnect data:', error);
        await resetWalletSession();
      });

    // Cleanup listener on unmount
    return () => {
      disposed = true;
    };
  }, [authenticate, resetWalletSession]);

  const connectWallet = async () => {
    const toastId = toast.loading('Waiting for Pera Wallet connection...');
    try {
      const wallet = await loadPeraWallet();
      const newAccounts = await wallet.connect();
      // Setup the disconnect event listener
      wallet.connector?.on?.('disconnect', disconnectWallet);
      const walletAddress = newAccounts[0];
      setAddress(walletAddress);
      
      // Authenticate after connecting
      await authenticate(walletAddress, toastId);
    } catch (err: unknown) {
      const error = err as PeraWalletError;
      const errorMessage = error?.message ?? '';

      if (errorMessage.includes('Failed to execute \'importKey\' on \'SubtleCrypto\'')) {
        await resetWalletSession();
        toast.error('A stale wallet session was cleared. Please connect Pera Wallet again.', { id: toastId });
        return;
      }

      if (error?.data?.type !== 'SESSION_CONNECT') {
        console.log('Failed to connect to Pera Wallet:', error);
        toast.error('Failed to connect to Pera Wallet.', { id: toastId });
      } else {
        toast.dismiss(toastId);
      }
    }
  };

  const disconnectWallet = () => {
    void resetWalletSession();
  };

  // Helper to get auth headers for API calls
  const getAuthHeaders = useCallback((): Record<string, string> => {
    const headers: Record<string, string> = {
      'Content-Type': 'application/json',
    };
    if (authToken) {
      headers['Authorization'] = `Bearer ${authToken}`;
    }
    return headers;
  }, [authToken]);

  return (
    <WalletContext.Provider value={{ address, authToken, connectWallet, disconnectWallet, getAuthHeaders }}>
      {children}
    </WalletContext.Provider>
  );
};

export const useWallet = () => {
  const context = useContext(WalletContext);
  if (context === undefined) {
    throw new Error('useWallet must be used within a WalletProvider');
  }
  return context;
};
