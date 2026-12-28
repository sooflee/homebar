import { QRCodeSVG } from 'qrcode.react'
import './PayLink.css'

function formatExpiry(timestamp: string): string {
  const date = new Date(timestamp)
  return Number.isNaN(date.getTime()) ? timestamp : date.toLocaleString()
}

export default function PayLink({
  url,
  expiresAt,
  showQr = true,
}: {
  url: string
  expiresAt?: string | null
  showQr?: boolean
}) {
  return (
    <div className="checkout-link">
      <p className="checkout-link-row">
        <a href={url} target="_blank" rel="noreferrer" className="checkout-link-anchor">
          Open checkout link
        </a>
        {expiresAt && (
          <span className="checkout-link-expiry">
            Expires <time dateTime={expiresAt}>{formatExpiry(expiresAt)}</time>
          </span>
        )}
      </p>
      {showQr && (
        <div className="checkout-link-qr" role="img" aria-label="Checkout link QR code">
          <QRCodeSVG
            value={url}
            size={140}
            level="M"
            marginSize={4}
            aria-hidden="true"
            focusable="false"
          />
        </div>
      )}
    </div>
  )
}
