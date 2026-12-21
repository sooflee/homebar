import { useParams } from 'react-router-dom'
import GuestMenu from '../GuestMenu'

export const path = '/b/:slug'

export default function GuestMenuPage() {
  const { slug = '' } = useParams()
  return <GuestMenu slug={slug} />
}
