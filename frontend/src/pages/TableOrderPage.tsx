import { useParams } from 'react-router-dom'
import GuestMenu from '../GuestMenu'

export const path = '/t/:qrToken'

export default function TableOrderPage() {
  const { qrToken = '' } = useParams()
  return <GuestMenu tableToken={qrToken} />
}
