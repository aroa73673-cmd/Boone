import XCTest
@testable import BooneApp

final class AppItemTests: XCTestCase {
    func testSampleAppsHaveUniqueSlugsAndBundleIDs() {
        let slugs = AppItem.samples.map(\.slug)
        XCTAssertEqual(slugs.count, Set(slugs).count, "Slugs must be unique — they are the registry keys.")

        let bundleIDs = AppItem.samples.map(\.bundleID)
        XCTAssertEqual(bundleIDs.count, Set(bundleIDs).count, "Bundle IDs must be unique.")
    }

    func testSampleAppsHaveNonEmptyDescriptions() {
        for app in AppItem.samples {
            XCTAssertFalse(app.name.isEmpty)
            XCTAssertFalse(app.bundleID.isEmpty)
            XCTAssertFalse(app.shortDescription.isEmpty)
        }
    }

    func testReferenceAppIsFavouriteByDefault() {
        let boone = AppItem.samples.first { $0.slug == "boone" }
        XCTAssertNotNil(boone)
        XCTAssertTrue(boone!.isFavourite)
        XCTAssertEqual(boone!.bundleID, "com.boone.app")
    }

    func testAppItemRoundTripsThroughJSON() throws {
        let app = AppItem.samples[0]
        let data = try JSONEncoder().encode(app)
        let decoded = try JSONDecoder().decode(AppItem.self, from: data)
        XCTAssertEqual(decoded, app)
    }
}

final class BuildJobTests: XCTestCase {
    func testDurationIsNilWhileRunning() {
        let job = BuildJob(
            appSlug: "boone", appName: "Boone", status: .running,
            startedAt: Date(), runNumber: 1
        )
        XCTAssertNil(job.duration)
        XCTAssertEqual(job.durationText, "—")
    }

    func testDurationTextFormatsMinutesAndSeconds() {
        let job = BuildJob(
            appSlug: "boone", appName: "Boone", status: .succeeded,
            startedAt: Date(timeIntervalSinceNow: -125),
            finishedAt: Date(),
            runNumber: 1
        )
        XCTAssertEqual(job.durationText, "2m 5s")
    }

    func testTerminalStatuses() {
        XCTAssertTrue(BuildStatus.succeeded.isTerminal)
        XCTAssertTrue(BuildStatus.failed.isTerminal)
        XCTAssertTrue(BuildStatus.neverBuilt.isTerminal)
        XCTAssertFalse(BuildStatus.queued.isTerminal)
        XCTAssertFalse(BuildStatus.running.isTerminal)
    }
}
