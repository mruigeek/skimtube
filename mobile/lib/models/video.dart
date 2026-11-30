class VideoModel {
  final int id;
  final String videoId;
  final String channelId;
  final String channelName;
  final String title;
  final String publishedAt;
  final String thumbnailUrl;
  final String shortSummary;
  final String contentType;
  bool isBookmarked;
  final String? labelApi;
  final String? labelLocal;
  final String? summaryApi;
  final String? summaryLocal;
  final String summaryStatus;

  VideoModel({
    required this.id,
    required this.videoId,
    required this.channelId,
    required this.channelName,
    required this.title,
    required this.publishedAt,
    required this.thumbnailUrl,
    required this.shortSummary,
    required this.contentType,
    this.isBookmarked = false,
    this.labelApi,
    this.labelLocal,
    this.summaryApi,
    this.summaryLocal,
    this.summaryStatus = 'ready',
  });

  /// True until a device sends captions (or asks for a description-based summary).
  bool get isPending => summaryStatus == 'pending';

  /// True when the summary came from the video description rather than captions.
  bool get isDescriptionBased => (labelApi ?? labelLocal) == 'Description';

  String get fullSummary {
    if (summaryApi != null && summaryApi!.isNotEmpty) return summaryApi!;
    if (summaryLocal != null && summaryLocal!.isNotEmpty) return summaryLocal!;
    return shortSummary;
  }

  bool get hasFullSummary =>
      (summaryApi != null && summaryApi!.isNotEmpty) || (summaryLocal != null && summaryLocal!.isNotEmpty);

  factory VideoModel.fromJson(Map<String, dynamic> json) {
    return VideoModel(
      id: (json['id'] as num?)?.toInt() ?? 0,
      videoId: json['video_id'] ?? '',
      channelId: json['channel_id'] ?? '',
      channelName: json['channel_name'] ?? 'YouTube Channel',
      title: json['title'] ?? '',
      publishedAt: json['published_at'] ?? '',
      thumbnailUrl: json['thumbnail_url'] ?? '',
      shortSummary: json['short_summary'] ?? '',
      contentType: json['content_type'] ?? 'general',
      isBookmarked: json['is_bookmarked'] ?? false,
      labelApi: json['label_api'],
      labelLocal: json['label_local'],
      summaryApi: json['summary_api'],
      summaryLocal: json['summary_local'],
      summaryStatus: json['summary_status'] ?? 'ready',
    );
  }

  Map<String, dynamic> toJson() => {
        'id': id,
        'video_id': videoId,
        'channel_id': channelId,
        'channel_name': channelName,
        'title': title,
        'published_at': publishedAt,
        'thumbnail_url': thumbnailUrl,
        'short_summary': shortSummary,
        'content_type': contentType,
        'is_bookmarked': isBookmarked,
        'label_api': labelApi,
        'label_local': labelLocal,
        'summary_api': summaryApi,
        'summary_local': summaryLocal,
        'summary_status': summaryStatus,
      };
}
