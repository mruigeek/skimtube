import 'package:flutter_test/flutter_test.dart';
import 'package:skimtube/models/channel.dart';
import 'package:skimtube/models/video.dart';

void main() {
  group('VideoModel', () {
    final json = {
      'id': 123,
      'video_id': 'dQw4w9WgXcQ',
      'channel_id': 'UCaaaaaaaaaaaaaaaaaaaaaa',
      'channel_name': 'Tech Channel',
      'title': 'Test Video Title',
      'published_at': '2026-07-31T12:00:00+00:00',
      'short_summary': 'This is a short summary.',
      'content_type': 'tech',
      'thumbnail_url': 'https://img.youtube.com/vi/dQw4w9WgXcQ/hqdefault.jpg',
      'summary_api': '## Key Takeaways\n- one',
    };

    test('fromJson parses fields', () {
      final video = VideoModel.fromJson(json);
      expect(video.id, 123);
      expect(video.videoId, 'dQw4w9WgXcQ');
      expect(video.channelName, 'Tech Channel');
      expect(video.isBookmarked, false);
      expect(video.hasFullSummary, true);
      expect(video.fullSummary, startsWith('## Key'));
    });

    test('toJson round-trips for on-device bookmarks', () {
      final video = VideoModel.fromJson(json)..isBookmarked = true;
      final copy = VideoModel.fromJson(video.toJson());
      expect(copy.videoId, video.videoId);
      expect(copy.summaryApi, video.summaryApi);
      expect(copy.isBookmarked, true);
    });

    test('fullSummary falls back to short summary', () {
      final video = VideoModel.fromJson({...json, 'summary_api': null});
      expect(video.hasFullSummary, false);
      expect(video.fullSummary, 'This is a short summary.');
    });
  });

  test('ChannelModel.fromJson parses', () {
    final channel = ChannelModel.fromJson({'channel_id': 'UC123456789', 'name': 'Marques Brownlee'});
    expect(channel.channelId, 'UC123456789');
    expect(channel.name, 'Marques Brownlee');
  });
}
