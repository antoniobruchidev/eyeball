import { ReposList } from '@/ReposList';
import { TabScreen } from '@/TabScreen';

export default function ReposScreen() {
  return <TabScreen name="repos" List={ReposList} />;
}
