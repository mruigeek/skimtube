import 'dart:async';

import 'package:flutter/widgets.dart';
import 'package:flutter_tts/flutter_tts.dart';

import '../models/channel.dart';
import '../models/video.dart';
import '../services/api_service.dart';
import '../services/caption_service.dart';

class AppProvider with ChangeNotifier {
  AppProvider({ApiService? apiService, CaptionService? captionService, FlutterTts? tts, bool autoLoad = true})
      : _apiService = apiService ?? ApiService(),
        _captions = captionService ?? YoutubeCaptionService(),
        _ttsOverride = tts {
    if (autoLoad) {
      _initTts();
      init();
    }
  }

  final ApiService _apiService;
  final CaptionService _captions;
  final FlutterTts? _ttsOverride;
  FlutterTts? _ttsInstance;
  FlutterTts get _tts => _ttsInstance ??= _ttsOverride ?? FlutterTts();

  static const Duration syncPollInterval = Duration(seconds: 5);
  static const int maxSyncPolls = 48; // ~4 minutes
  static const int maxSummariesPerPass = 8;

  List<VideoModel> _videos = [];
  List<VideoModel> _bookmarks = [];
  List<ChannelModel> _channels = [];
  bool _isLoading = false;
  bool _hasLoadedOnce = false;
  bool _isSyncing = false;
  bool _isOnline = true;
  String? _errorMessage;
  String _serverUrl = '';

  String _selectedCategory = 'All';
  bool _showBookmarkedOnly = false;
  String _searchQuery = '';

  bool _isPlayingTts = false;
  String? _currentlySpeakingVideoId;
  bool _disposed = false;

  final Set<String> _summarizing = {};
  final Set<String> _summaryAttempted = {};
  bool _summaryPassRunning = false;
  String? _contactEmail;

  List<VideoModel> get videos => _showBookmarkedOnly ? _bookmarks : _videos;
  List<VideoModel> get bookmarks => List.unmodifiable(_bookmarks);
  List<ChannelModel> get channels => List.unmodifiable(_channels);
  bool get isLoading => _isLoading;
  bool get hasLoadedOnce => _hasLoadedOnce;
  bool get isSyncing => _isSyncing;
  bool get isOnline => _isOnline;
  String? get errorMessage => _errorMessage;
  String get serverUrl => _serverUrl;
  String get selectedCategory => _selectedCategory;
  bool get showBookmarkedOnly => _showBookmarkedOnly;
  String get searchQuery => _searchQuery;
  bool get isPlayingTts => _isPlayingTts;
  String? get currentlySpeakingVideoId => _currentlySpeakingVideoId;
  bool isSummarizing(String videoId) => _summarizing.contains(videoId);
  String? get contactEmail => _contactEmail;

  Future<void> init() async {
    _serverUrl = await _apiService.getServerUrl();
    _channels = await _apiService.getLocalChannels();
    _bookmarks = await _apiService.getBookmarks();
    _notify();
    unawaited(_loadServerInfo());
    await refreshFeed();
  }

  Future<void> _loadServerInfo() async {
    final email = (await _apiService.getServerInfo())?['contact_email'];
    if (email is String && email.contains('@')) {
      _contactEmail = email;
      _notify();
    }
  }

  void _notify() {
    if (!_disposed) notifyListeners();
  }

  @override
  void dispose() {
    _disposed = true;
    _ttsInstance?.stop();
    super.dispose();
  }

  void _initTts() {
    _tts.setStartHandler(() {
      _isPlayingTts = true;
      _notify();
    });
    _tts.setCompletionHandler(_resetTts);
    _tts.setCancelHandler(_resetTts);
    _tts.setErrorHandler((_) => _resetTts());
  }

  void _resetTts() {
    _isPlayingTts = false;
    _currentlySpeakingVideoId = null;
    _notify();
  }

  Future<void> setServerUrl(String url) async {
    await _apiService.setServerUrl(url);
    _serverUrl = await _apiService.getServerUrl();
    _notify();
    await refreshFeed();
  }

  List<String> get _channelIds => _channels.map((c) => c.channelId).toList();

  Future<void> refreshFeed() async {
    if (_channels.isEmpty) {
      _videos = [];
      _errorMessage = null;
      _hasLoadedOnce = true;
      _notify();
      return;
    }
    _isLoading = true;
    _notify();
    try {
      final fresh = await _apiService.getVideos(
        channelIds: _channelIds,
        category: _selectedCategory,
        search: _searchQuery,
      );
      final saved = {for (final b in _bookmarks) b.videoId};
      for (final v in fresh) {
        v.isBookmarked = saved.contains(v.videoId);
      }
      _videos = fresh;
      _errorMessage = null;
      _isOnline = true;
      unawaited(summarizePending());
    } on ApiException catch (e) {
      _errorMessage = e.message;
      _isOnline = !e.isNetworkError;
    } catch (_) {
      _errorMessage = "Couldn't load your feed. Please try again.";
    } finally {
      _isLoading = false;
      _hasLoadedOnce = true;
      _notify();
    }
  }

  /// Summarizes pending videos one at a time: captions are fetched on this
  /// device and only their text is sent to the server, which falls back to the
  /// public description when captions aren't available.
  Future<void> summarizePending() async {
    if (_summaryPassRunning) return;
    _summaryPassRunning = true;
    try {
      // Description summaries are upgraded once when this device can fetch captions.
      final pending = _videos
          .where((v) => v.isPending || (_captions.isSupported && v.isDescriptionBased))
          .where((v) => !_summaryAttempted.contains(v.videoId))
          .take(maxSummariesPerPass)
          .toList();
      for (final video in pending) {
        if (_disposed) return;
        _summaryAttempted.add(video.videoId);
        _summarizing.add(video.videoId);
        _notify();
        try {
          final transcript = _captions.isSupported ? await _captions.fetchTranscript(video.videoId) : null;
          if (transcript == null && !video.isPending) {
            // Auto-captions often appear hours after upload; try again on the next refresh.
            _summaryAttempted.remove(video.videoId);
            continue;
          }
          final updated = await _apiService.summarizeVideo(video.videoId, transcript: transcript);
          if (updated != null) _replaceVideo(updated);
        } on ApiException catch (e) {
          // Let the next refresh retry once the server can summarize again.
          _summaryAttempted.remove(video.videoId);
          debugPrint('Summary failed for ${video.videoId}: ${e.message}');
          if (e.isNetworkError || e.message.contains('too often') || e.message.contains('busy')) break;
        } catch (e) {
          _summaryAttempted.remove(video.videoId);
          debugPrint('Summary failed for ${video.videoId}: $e');
        } finally {
          _summarizing.remove(video.videoId);
          _notify();
        }
      }
    } finally {
      _summaryPassRunning = false;
    }
  }

  void _replaceVideo(VideoModel updated) {
    final bookmarked = isBookmarked(updated.videoId);
    updated.isBookmarked = bookmarked;
    final i = _videos.indexWhere((v) => v.videoId == updated.videoId);
    if (i >= 0) _videos[i] = updated;
    final b = _bookmarks.indexWhere((v) => v.videoId == updated.videoId);
    if (b >= 0) {
      _bookmarks[b] = updated;
      unawaited(_apiService.saveBookmarks(_bookmarks));
    }
  }

  Future<void> fetchChannels() async {
    _channels = await _apiService.getLocalChannels();
    _notify();
  }

  void setCategory(String category) {
    if (_selectedCategory != category) {
      _selectedCategory = category;
      refreshFeed();
    }
  }

  void toggleBookmarkedOnly() {
    _showBookmarkedOnly = !_showBookmarkedOnly;
    _notify();
  }

  void setBookmarkedOnly(bool val) {
    if (_showBookmarkedOnly != val) {
      _showBookmarkedOnly = val;
      _notify();
    }
  }

  void setSearchQuery(String query) {
    _searchQuery = query.trim();
    refreshFeed();
  }

  bool isBookmarked(String videoId) => _bookmarks.any((b) => b.videoId == videoId);

  Future<void> toggleBookmark(VideoModel video) async {
    final existing = _bookmarks.indexWhere((b) => b.videoId == video.videoId);
    if (existing >= 0) {
      _bookmarks.removeAt(existing);
      _setBookmarkFlag(video.videoId, false);
      _notify();
      await _apiService.saveBookmarks(_bookmarks);
      return;
    }

    video.isBookmarked = true;
    _bookmarks.insert(0, video);
    _setBookmarkFlag(video.videoId, true);
    _notify();
    await _apiService.saveBookmarks(_bookmarks);

    if (!video.hasFullSummary) {
      try {
        final detail = await _apiService.getVideoDetail(video.videoId)
          ..isBookmarked = true;
        final idx = _bookmarks.indexWhere((b) => b.videoId == video.videoId);
        if (idx >= 0) {
          _bookmarks[idx] = detail;
          await _apiService.saveBookmarks(_bookmarks);
        }
      } catch (_) {}
    }
  }

  void _setBookmarkFlag(String videoId, bool value) {
    for (final v in _videos) {
      if (v.videoId == videoId) v.isBookmarked = value;
    }
  }

  /// Adds a channel and starts a sync for it. Returns the resolved channel.
  Future<ChannelModel> addChannel(String input) async {
    final channel = await _apiService.addChannel(input);
    await fetchChannels();
    unawaited(triggerSync());
    return channel;
  }

  /// Removes a channel from this device. Returns its former index for [restoreChannel].
  Future<int> removeChannel(String channelId) async {
    final index = await _apiService.removeChannel(channelId);
    await fetchChannels();
    _videos = _videos.where((v) => v.channelId != channelId).toList();
    _notify();
    return index;
  }

  Future<void> restoreChannel(ChannelModel channel, int index) async {
    await _apiService.restoreChannel(channel, index);
    await fetchChannels();
    await refreshFeed();
  }

  /// Starts a server sync for this device's channels, waits for it to finish
  /// and returns a short user-facing result message.
  Future<String> triggerSync() async {
    if (_isSyncing) return 'A sync is already in progress.';
    if (_channels.isEmpty) return 'Add a channel first.';
    _isSyncing = true;
    _notify();
    final before = _videos.map((v) => v.videoId).toSet();
    try {
      if (!await _apiService.triggerSync(_channelIds)) {
        return 'Another sync is running on the server. Please try again in a few minutes.';
      }
      for (var i = 0; i < maxSyncPolls; i++) {
        await Future.delayed(syncPollInterval);
        if (_disposed) return '';
        if (!await _apiService.checkSyncStatus()) break;
      }
      await refreshFeed();
      if (_errorMessage != null) return _errorMessage!;
      final added = _videos.where((v) => !before.contains(v.videoId)).length;
      if (added > 0) return '$added new digest${added == 1 ? '' : 's'} ready.';
      return "You're all caught up. No new videos in the last 24 hours.";
    } on ApiException catch (e) {
      return e.message;
    } catch (_) {
      return "Couldn't sync right now. Please try again.";
    } finally {
      _isSyncing = false;
      _notify();
    }
  }

  Future<void> speakShortSummary(VideoModel video) async {
    if (_isPlayingTts && _currentlySpeakingVideoId == video.videoId) {
      await stopTts();
      return;
    }
    await stopTts();
    _currentlySpeakingVideoId = video.videoId;
    _isPlayingTts = true;
    _notify();

    try {
      final locale = WidgetsBinding.instance.platformDispatcher.locale.toLanguageTag();
      final available = await _tts.isLanguageAvailable(locale);
      await _tts.setLanguage(available == true ? locale : 'en-US');
      await _tts.setSpeechRate(0.5);
      await _tts.speak('${video.title}. ${video.shortSummary}');
    } catch (e) {
      debugPrint('TTS failed: $e');
      _resetTts();
    }
  }

  Future<void> stopTts() async {
    if (!_isPlayingTts && _currentlySpeakingVideoId == null) return;
    try {
      await _tts.stop();
    } catch (_) {}
    _resetTts();
  }

  /// Full digest from the server, falling back to the on-device bookmark copy.
  Future<VideoModel> fetchFullVideoDetail(String videoId) async {
    try {
      return await _apiService.getVideoDetail(videoId);
    } catch (_) {
      final saved = _bookmarks.where((b) => b.videoId == videoId && b.hasFullSummary);
      if (saved.isNotEmpty) return saved.first;
      rethrow;
    }
  }
}
